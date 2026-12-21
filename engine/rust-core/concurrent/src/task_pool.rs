//! Async task pool with prioritization and resource awareness.

use super::ConcurrentError;
use crate::Result;
use futures::future::BoxFuture;
use std::future::Future;
use std::sync::Arc;
use tokio::sync::{mpsc, Semaphore};
use tokio::task::JoinHandle;
use tracing::{debug, info};

pub type TaskFn = Box<dyn FnOnce() -> BoxFuture<'static, ()> + Send + 'static>;

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum TaskPriority {
    Low = 0,
    Normal = 1,
    High = 2,
    Critical = 3,
}

struct QueuedTask {
    priority: TaskPriority,
    task: TaskFn,
    id: u64,
}

pub struct TaskPool {
    sender: mpsc::Sender<QueuedTask>,
    handles: Vec<JoinHandle<()>>,
    semaphore: Arc<Semaphore>,
    next_id: Arc<std::sync::atomic::AtomicU64>,
    worker_count: usize,
}

impl TaskPool {
    pub fn new(worker_count: usize, max_concurrent: usize) -> Self {
        let (sender, receiver) = mpsc::channel(1024);
        let semaphore = Arc::new(Semaphore::new(max_concurrent));
        let next_id = Arc::new(std::sync::atomic::AtomicU64::new(0));
        let receiver = Arc::new(tokio::sync::Mutex::new(receiver));
        let mut handles = Vec::new();

        for i in 0..worker_count {
            let receiver = receiver.clone();
            let semaphore = semaphore.clone();
            let handle = tokio::spawn(async move {
                Self::worker(i, receiver, semaphore).await;
            });
            handles.push(handle);
        }

        info!(
            "TaskPool started with {} workers, max {} concurrent tasks",
            worker_count, max_concurrent
        );

        Self {
            sender,
            handles,
            semaphore,
            next_id,
            worker_count,
        }
    }

    async fn worker(
        id: usize,
        receiver: Arc<tokio::sync::Mutex<mpsc::Receiver<QueuedTask>>>,
        semaphore: Arc<Semaphore>,
    ) {
        debug!("Worker {} started", id);
        loop {
            let task = {
                let mut rx = receiver.lock().await;
                rx.recv().await
            };

            match task {
                Some(queued) => {
                    let _permit = semaphore.acquire().await.expect("Semaphore closed");
                    debug!(
                        "Worker {} executing task {} (priority: {:?})",
                        id, queued.id, queued.priority
                    );
                    (queued.task)().await;
                    debug!("Worker {} completed task {}", id, queued.id);
                }
                None => {
                    debug!("Worker {} shutting down", id);
                    break;
                }
            }
        }
    }

    pub async fn spawn<F, Fut>(&self, priority: TaskPriority, f: F) -> Result<()>
    where
        F: FnOnce() -> Fut + Send + 'static,
        Fut: Future<Output = ()> + Send + 'static,
    {
        let task_fn: TaskFn = Box::new(move || Box::pin(f()));
        let id = self
            .next_id
            .fetch_add(1, std::sync::atomic::Ordering::Relaxed);

        self.sender
            .send(QueuedTask {
                priority,
                task: task_fn,
                id,
            })
            .await
            .map_err(|_| ConcurrentError::TaskFailed("Task queue closed".to_string()))?;

        Ok(())
    }

    pub async fn spawn_blocking<F, R>(&self, priority: TaskPriority, f: F) -> Result<R>
    where
        F: FnOnce() -> R + Send + 'static,
        R: Send + 'static,
    {
        let (tx, rx) = tokio::sync::oneshot::channel();
        self.spawn(priority, move || async move {
            let result = f();
            let _ = tx.send(result);
        })
        .await?;
        rx.await
            .map_err(|_| ConcurrentError::TaskFailed("Task cancelled".to_string()))
    }

    pub fn available_permits(&self) -> usize {
        self.semaphore.available_permits()
    }

    pub fn worker_count(&self) -> usize {
        self.worker_count
    }

    pub async fn shutdown(self) {
        drop(self.sender);
        for handle in self.handles {
            handle.await.ok();
        }
        info!("TaskPool shut down");
    }
}

pub struct PrioritizedTaskPool {
    pools: [mpsc::Sender<QueuedTask>; 4],
    semaphore: Arc<Semaphore>,
    next_id: Arc<std::sync::atomic::AtomicU64>,
    handles: Vec<JoinHandle<()>>,
}

impl PrioritizedTaskPool {
    pub fn new(worker_count: usize, max_concurrent: usize) -> Self {
        let semaphore = Arc::new(Semaphore::new(max_concurrent));
        let next_id = Arc::new(std::sync::atomic::AtomicU64::new(0));
        let mut pools = Vec::new();
        let mut handles = Vec::new();

        for priority in 0..4 {
            let (tx, rx) = mpsc::channel(256);
            let rx = Arc::new(tokio::sync::Mutex::new(rx));
            let semaphore = semaphore.clone();
            pools.push(tx);

            for i in 0..worker_count {
                let rx = rx.clone();
                let semaphore = semaphore.clone();
                handles.push(tokio::spawn(async move {
                    Self::priority_worker(priority, i, rx, semaphore).await;
                }));
            }
        }

        Self {
            pools: pools.try_into().unwrap(),
            semaphore,
            next_id,
            handles,
        }
    }

    async fn priority_worker(
        priority: usize,
        id: usize,
        receiver: Arc<tokio::sync::Mutex<mpsc::Receiver<QueuedTask>>>,
        semaphore: Arc<Semaphore>,
    ) {
        debug!("Priority worker {} (level {}) started", id, priority);
        loop {
            let task = {
                let mut rx = receiver.lock().await;
                rx.recv().await
            };
            match task {
                Some(queued) => {
                    let _permit = semaphore.acquire().await.expect("Semaphore closed");
                    debug!(
                        "Priority worker {} executing task {} (priority: {})",
                        id, queued.id, priority
                    );
                    (queued.task)().await;
                }
                None => break,
            }
        }
    }

    pub fn available_permits(&self) -> usize {
        self.semaphore.available_permits()
    }

    pub async fn spawn<F, Fut>(&self, priority: TaskPriority, f: F) -> Result<()>
    where
        F: FnOnce() -> Fut + Send + 'static,
        Fut: Future<Output = ()> + Send + 'static,
    {
        let task_fn: TaskFn = Box::new(move || Box::pin(f()));
        let id = self
            .next_id
            .fetch_add(1, std::sync::atomic::Ordering::Relaxed);

        let idx = priority as usize;
        self.pools[idx]
            .send(QueuedTask {
                priority,
                task: task_fn,
                id,
            })
            .await
            .map_err(|_| ConcurrentError::TaskFailed("Task queue closed".to_string()))?;

        Ok(())
    }

    pub async fn shutdown(self) {
        for pool in self.pools {
            drop(pool);
        }
        for handle in self.handles {
            handle.await.ok();
        }
        info!("PrioritizedTaskPool shut down");
    }
}
