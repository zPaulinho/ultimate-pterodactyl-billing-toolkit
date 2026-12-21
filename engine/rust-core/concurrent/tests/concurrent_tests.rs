use hosting_deployer_concurrent::limiter::{ConcurrencyLimiter, ResourceUsage};
use hosting_deployer_concurrent::monitor::{MonitorConfig, ResourceMonitor};
use hosting_deployer_concurrent::scheduler::{
    ExecutionResult, ResourceCost, StepExecutor, StepNode, StepScheduler,
};
use hosting_deployer_concurrent::task_pool::{TaskPool, TaskPriority};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;

struct CountingExecutor(Arc<AtomicUsize>);

impl StepExecutor for CountingExecutor {
    fn execute(&self, step: StepNode) -> hosting_deployer_concurrent::Result<ExecutionResult> {
        self.0.fetch_add(1, Ordering::SeqCst);
        Ok(ExecutionResult {
            step_id: step.id,
            step_name: step.name,
            success: true,
            output: Some("ok".into()),
            error: None,
        })
    }
}

#[tokio::test]
async fn scheduler_runs_steps_in_dependency_order() {
    let limits = ResourceCost {
        cpu_cores: 4.0,
        memory_mb: 4096,
        disk_mb: 10_000,
        network_mbps: 1000,
    };
    let mut scheduler = StepScheduler::new(2, limits);
    scheduler
        .add_step(StepNode::new("a".into(), "A".into()))
        .unwrap();
    scheduler
        .add_step(StepNode::new("b".into(), "B".into()).with_dependency("a".into()))
        .unwrap();
    scheduler.finalize().unwrap();
    assert!(!scheduler.is_complete());

    let counter = Arc::new(AtomicUsize::new(0));
    let executor: Arc<dyn StepExecutor> = Arc::new(CountingExecutor(counter.clone()));

    let first = scheduler
        .execute_next(executor.clone())
        .await
        .unwrap()
        .unwrap();
    assert_eq!(first.step_id, "a");
    assert!(first.success);
    assert!(!scheduler.is_complete());

    let second = scheduler.execute_next(executor).await.unwrap().unwrap();
    assert_eq!(second.step_id, "b");
    assert!(scheduler.is_complete());
    assert_eq!(counter.load(Ordering::SeqCst), 2);
}

#[tokio::test]
async fn scheduler_detects_cycles() {
    let limits = ResourceCost {
        cpu_cores: 4.0,
        memory_mb: 1024,
        disk_mb: 100,
        network_mbps: 100,
    };
    let mut scheduler = StepScheduler::new(2, limits);
    scheduler
        .add_step(StepNode::new("a".into(), "A".into()).with_dependency("b".into()))
        .unwrap();
    scheduler
        .add_step(StepNode::new("b".into(), "B".into()).with_dependency("a".into()))
        .unwrap();
    assert!(scheduler.finalize().is_err());
}

#[tokio::test]
async fn task_pool_executes_tasks_and_reports_permits() {
    let pool = TaskPool::new(2, 2);
    assert_eq!(pool.worker_count(), 2);
    assert_eq!(pool.available_permits(), 2);

    let done = Arc::new(AtomicUsize::new(0));
    let done_clone = done.clone();
    pool.spawn(TaskPriority::High, move || async move {
        done_clone.fetch_add(1, Ordering::SeqCst);
    })
    .await
    .unwrap();

    for _ in 0..50 {
        if done.load(Ordering::SeqCst) == 1 {
            break;
        }
        tokio::time::sleep(Duration::from_millis(10)).await;
    }
    assert_eq!(done.load(Ordering::SeqCst), 1);
    pool.shutdown().await;
}

#[tokio::test]
async fn limiter_tracks_and_releases_permits() {
    let limiter = ConcurrencyLimiter::new(2, None);
    let permit = limiter.acquire("test", 1).await.unwrap();
    assert_eq!(limiter.get_usage().active_tasks, 1);
    assert!(limiter.try_acquire("test", 1).unwrap().is_none());
    drop(permit);
    assert_eq!(limiter.get_usage().active_tasks, 0);
    assert!(limiter.try_acquire("test", 1).unwrap().is_some());
}

#[test]
fn limiter_quota_check_rejects_excess() {
    let limiter = ConcurrencyLimiter::new(1, None);
    limiter.update_usage(ResourceUsage {
        cpu_percent: 79.0,
        ..Default::default()
    });
    let required = ResourceUsage {
        cpu_percent: 5.0,
        ..Default::default()
    };
    assert!(limiter.check_quota(&required).is_err());
}

#[tokio::test]
async fn monitor_collects_snapshots() {
    let mut monitor = ResourceMonitor::new(MonitorConfig {
        sample_interval_ms: 50,
        history_size: 5,
        ..Default::default()
    });
    monitor.start();
    tokio::time::sleep(Duration::from_millis(250)).await;
    let snapshots = monitor.get_history();
    assert!(
        !snapshots.is_empty(),
        "monitor should collect at least one snapshot"
    );
    assert!(snapshots.last().unwrap().memory_total_mb > 0);
    monitor.stop();
}
