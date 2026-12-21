//! DAG-based step scheduler for installation workflows.

use super::ConcurrentError;
use crate::Result;
use petgraph::graph::{DiGraph, NodeIndex};
use std::collections::{HashMap, HashSet, VecDeque};
use std::sync::Arc;
use tokio::sync::Semaphore;
use tracing::{info, warn};

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum StepStatus {
    Pending,
    Running,
    Completed,
    Failed,
    Skipped,
    Cancelled,
}

#[derive(Debug, Clone)]
pub struct StepNode {
    pub id: String,
    pub name: String,
    pub dependencies: Vec<String>,
    pub priority: crate::task_pool::TaskPriority,
    pub estimated_duration_ms: u64,
    pub resource_cost: ResourceCost,
    pub status: StepStatus,
    pub retry_count: u32,
    pub max_retries: u32,
}

#[derive(Debug, Clone, Default)]
pub struct ResourceCost {
    pub cpu_cores: f32,
    pub memory_mb: u64,
    pub disk_mb: u64,
    pub network_mbps: u64,
}

impl StepNode {
    pub fn new(id: String, name: String) -> Self {
        Self {
            id,
            name,
            dependencies: Vec::new(),
            priority: crate::task_pool::TaskPriority::Normal,
            estimated_duration_ms: 60_000,
            resource_cost: ResourceCost::default(),
            status: StepStatus::Pending,
            retry_count: 0,
            max_retries: 3,
        }
    }

    pub fn with_dependency(mut self, dep: String) -> Self {
        self.dependencies.push(dep);
        self
    }

    pub fn with_priority(mut self, priority: crate::task_pool::TaskPriority) -> Self {
        self.priority = priority;
        self
    }

    pub fn with_resource_cost(mut self, cost: ResourceCost) -> Self {
        self.resource_cost = cost;
        self
    }
}

pub struct StepScheduler {
    graph: DiGraph<StepNode, ()>,
    node_indices: HashMap<String, NodeIndex>,
    pending: VecDeque<NodeIndex>,
    running: HashSet<NodeIndex>,
    completed: HashSet<NodeIndex>,
    failed: HashSet<NodeIndex>,
    resource_limits: ResourceCost,
    current_usage: ResourceCost,
    semaphore: Arc<Semaphore>,
    max_concurrent: usize,
}

impl StepScheduler {
    pub fn new(max_concurrent: usize, resource_limits: ResourceCost) -> Self {
        Self {
            graph: DiGraph::new(),
            node_indices: HashMap::new(),
            pending: VecDeque::new(),
            running: HashSet::new(),
            completed: HashSet::new(),
            failed: HashSet::new(),
            resource_limits,
            current_usage: ResourceCost::default(),
            semaphore: Arc::new(Semaphore::new(max_concurrent)),
            max_concurrent,
        }
    }

    pub fn add_step(&mut self, step: StepNode) -> Result<()> {
        if self.node_indices.contains_key(&step.id) {
            return Err(ConcurrentError::SchedulerError(format!(
                "Step {} already exists",
                step.id
            )));
        }

        let step_id = step.id.clone();
        let dependencies = step.dependencies.clone();
        let idx = self.graph.add_node(step);
        self.node_indices.insert(step_id, idx);

        // Add edges for dependencies
        for dep_id in &dependencies {
            if let Some(&dep_idx) = self.node_indices.get(dep_id) {
                self.graph.add_edge(dep_idx, idx, ());
            } else {
                // Dependency will be added later - we'll handle this in finalize()
            }
        }

        Ok(())
    }

    pub fn finalize(&mut self) -> Result<()> {
        // Add edges for dependencies that were added after their dependents
        let edges: Vec<(String, String)> = self
            .graph
            .node_weights()
            .flat_map(|node| {
                node.dependencies
                    .iter()
                    .map(move |dep| (dep.clone(), node.id.clone()))
            })
            .collect();

        for (dep_id, step_id) in edges {
            if let (Some(&dep_idx), Some(&step_idx)) = (
                self.node_indices.get(&dep_id),
                self.node_indices.get(&step_id),
            ) {
                self.graph.add_edge(dep_idx, step_idx, ());
            }
        }

        // Check for cycles
        if petgraph::algo::is_cyclic_directed(&self.graph) {
            return Err(ConcurrentError::SchedulerError(
                "Dependency graph has cycles".to_string(),
            ));
        }

        // Initialize pending queue with root nodes (no dependencies)
        for idx in self.graph.node_indices() {
            if self
                .graph
                .edges_directed(idx, petgraph::Direction::Incoming)
                .count()
                == 0
            {
                self.pending.push_back(idx);
            }
        }

        // Sort pending by priority (highest first)
        self.pending.make_contiguous().sort_by(|a, b| {
            let a_prio = self.graph[*a].priority;
            let b_prio = self.graph[*b].priority;
            b_prio.cmp(&a_prio)
        });

        info!(
            "Scheduler finalized with {} steps, {} root nodes",
            self.graph.node_count(),
            self.pending.len()
        );
        Ok(())
    }

    pub async fn execute_next(
        &mut self,
        executor: Arc<dyn StepExecutor>,
    ) -> Result<Option<ExecutionResult>> {
        // Check if we can run more tasks
        if self.running.len() >= self.max_concurrent {
            return Ok(None);
        }

        // Find next runnable step
        let next_idx = self.find_runnable_step()?;
        if next_idx.is_none() {
            return Ok(None);
        }

        let idx = next_idx.unwrap();
        let step = self.graph[idx].clone();

        // Check resource availability
        if !self.can_allocate_resources(&step.resource_cost) {
            return Ok(None);
        }

        // Allocate resources
        self.allocate_resources(&step.resource_cost);
        self.running.insert(idx);
        self.pending.retain(|&x| x != idx);

        // Update step status
        if let Some(node) = self.graph.node_weight_mut(idx) {
            node.status = StepStatus::Running;
        }

        let step_id = step.id.clone();
        let step_name = step.name.clone();

        info!("Executing step: {} ({})", step_name, step_id);

        // Execute step
        let executor_clone = executor.clone();
        let step_clone = step.clone();
        let semaphore = self.semaphore.clone();

        let result = tokio::spawn(async move {
            let _permit = semaphore.acquire().await;
            executor_clone.execute(step_clone)
        })
        .await;

        match result {
            Ok(Ok(exec_result)) => {
                let response = ExecutionResult {
                    step_id,
                    step_name,
                    success: true,
                    output: exec_result.output.clone(),
                    error: None,
                };
                self.handle_completion(idx, exec_result);
                Ok(Some(response))
            }
            Ok(Err(e)) => {
                self.handle_failure(idx, e.clone());
                Ok(Some(ExecutionResult {
                    step_id,
                    step_name,
                    success: false,
                    output: None,
                    error: Some(e.to_string()),
                }))
            }
            Err(e) => {
                let err = ConcurrentError::TaskFailed(format!("Join error: {}", e));
                self.handle_failure(idx, err.clone());
                Ok(Some(ExecutionResult {
                    step_id,
                    step_name,
                    success: false,
                    output: None,
                    error: Some(err.to_string()),
                }))
            }
        }
    }

    fn find_runnable_step(&self) -> Result<Option<NodeIndex>> {
        // Look for a pending step whose dependencies are all completed
        for &idx in &self.pending {
            let step = &self.graph[idx];
            let deps_met = step.dependencies.iter().all(|dep| {
                self.node_indices
                    .get(dep)
                    .is_some_and(|&dep_idx| self.completed.contains(&dep_idx))
            });

            if deps_met && self.can_allocate_resources(&step.resource_cost) {
                return Ok(Some(idx));
            }
        }
        Ok(None)
    }

    fn can_allocate_resources(&self, cost: &ResourceCost) -> bool {
        self.current_usage.cpu_cores + cost.cpu_cores <= self.resource_limits.cpu_cores
            && self.current_usage.memory_mb + cost.memory_mb <= self.resource_limits.memory_mb
            && self.current_usage.disk_mb + cost.disk_mb <= self.resource_limits.disk_mb
            && self.current_usage.network_mbps + cost.network_mbps
                <= self.resource_limits.network_mbps
    }

    fn allocate_resources(&mut self, cost: &ResourceCost) {
        self.current_usage.cpu_cores += cost.cpu_cores;
        self.current_usage.memory_mb += cost.memory_mb;
        self.current_usage.disk_mb += cost.disk_mb;
        self.current_usage.network_mbps += cost.network_mbps;
    }

    fn release_resources(&mut self, cost: &ResourceCost) {
        self.current_usage.cpu_cores = (self.current_usage.cpu_cores - cost.cpu_cores).max(0.0);
        self.current_usage.memory_mb = self.current_usage.memory_mb.saturating_sub(cost.memory_mb);
        self.current_usage.disk_mb = self.current_usage.disk_mb.saturating_sub(cost.disk_mb);
        self.current_usage.network_mbps = self
            .current_usage
            .network_mbps
            .saturating_sub(cost.network_mbps);
    }

    fn handle_completion(&mut self, idx: NodeIndex, _result: ExecutionResult) {
        self.running.remove(&idx);
        self.completed.insert(idx);
        let cost = self.graph[idx].resource_cost.clone();
        self.release_resources(&cost);

        if let Some(node) = self.graph.node_weight_mut(idx) {
            node.status = StepStatus::Completed;
        }

        // Add newly runnable steps to pending
        self.update_pending();
    }

    fn handle_failure(&mut self, idx: NodeIndex, error: ConcurrentError) {
        self.running.remove(&idx);
        self.failed.insert(idx);
        let cost = self.graph[idx].resource_cost.clone();
        self.release_resources(&cost);

        if let Some(node) = self.graph.node_weight_mut(idx) {
            node.status = StepStatus::Failed;
            node.retry_count += 1;
        }

        warn!("Step {} failed: {}", self.graph[idx].name, error);

        // Check if we should retry
        if self.graph[idx].retry_count < self.graph[idx].max_retries {
            self.failed.remove(&idx);
            self.pending.push_back(idx);
            if let Some(node) = self.graph.node_weight_mut(idx) {
                node.status = StepStatus::Pending;
                info!(
                    "Scheduling retry {}/{} for step {}",
                    node.retry_count, node.max_retries, node.name
                );
            }
        }
    }

    fn update_pending(&mut self) {
        for idx in self.graph.node_indices() {
            if self.running.contains(&idx)
                || self.completed.contains(&idx)
                || self.failed.contains(&idx)
                || self.pending.contains(&idx)
            {
                continue;
            }
            let step = &self.graph[idx];
            if step.status != StepStatus::Pending {
                continue;
            }
            // Check if dependencies are met
            let deps_met = step.dependencies.iter().all(|dep| {
                self.node_indices
                    .get(dep)
                    .is_some_and(|&dep_idx| self.completed.contains(&dep_idx))
            });
            if deps_met {
                self.pending.push_back(idx);
            }
        }

        // Re-sort by priority
        self.pending.make_contiguous().sort_by(|a, b| {
            let a_prio = self.graph[*a].priority;
            let b_prio = self.graph[*b].priority;
            b_prio.cmp(&a_prio)
        });
    }

    pub fn is_complete(&self) -> bool {
        self.running.is_empty() && self.pending.is_empty()
    }

    pub fn has_failures(&self) -> bool {
        !self.failed.is_empty()
    }

    pub fn get_status(&self) -> SchedulerStatus {
        SchedulerStatus {
            total: self.graph.node_count(),
            pending: self.pending.len(),
            running: self.running.len(),
            completed: self.completed.len(),
            failed: self.failed.len(),
            current_usage: self.current_usage.clone(),
        }
    }
}

#[derive(Debug, Clone)]
pub struct ExecutionResult {
    pub step_id: String,
    pub step_name: String,
    pub success: bool,
    pub output: Option<String>,
    pub error: Option<String>,
}

#[derive(Debug, Clone)]
pub struct SchedulerStatus {
    pub total: usize,
    pub pending: usize,
    pub running: usize,
    pub completed: usize,
    pub failed: usize,
    pub current_usage: ResourceCost,
}

pub trait StepExecutor: Send + Sync {
    fn execute(&self, step: StepNode) -> Result<ExecutionResult>;
}

pub struct SimpleExecutor<F>
where
    F: Fn(StepNode) -> Result<ExecutionResult> + Send + Sync,
{
    executor: F,
}

impl<F> SimpleExecutor<F>
where
    F: Fn(StepNode) -> Result<ExecutionResult> + Send + Sync,
{
    pub fn new(executor: F) -> Self {
        Self { executor }
    }
}

impl<F> StepExecutor for SimpleExecutor<F>
where
    F: Fn(StepNode) -> Result<ExecutionResult> + Send + Sync,
{
    fn execute(&self, step: StepNode) -> Result<ExecutionResult> {
        (self.executor)(step)
    }
}
