//! Probe result caching with TTL support.

use super::models::{current_timestamp, CachedProbe, ProbeResult};
use crate::ScannerError;
use dashmap::DashMap;
use lru::LruCache;
use parking_lot::RwLock;
use serde::{Deserialize, Serialize};
use std::num::NonZeroUsize;
use std::sync::Arc;
use std::time::Duration;
use tracing::{debug, info};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CacheConfig {
    pub max_entries: usize,
    pub default_ttl_seconds: u64,
    pub cleanup_interval_seconds: u64,
    pub persist_path: Option<String>,
}

impl Default for CacheConfig {
    fn default() -> Self {
        Self {
            max_entries: 1000,
            default_ttl_seconds: 300, // 5 minutes
            cleanup_interval_seconds: 60,
            persist_path: None,
        }
    }
}

pub struct ProbeCache {
    memory_cache: Arc<DashMap<String, CachedProbe>>,
    lru_cache: Arc<RwLock<LruCache<String, ()>>>,
    config: CacheConfig,
    cleanup_task: Option<tokio::task::JoinHandle<()>>,
}

impl ProbeCache {
    pub fn new(config: CacheConfig) -> Self {
        let cache = Arc::new(DashMap::with_capacity(config.max_entries));
        let lru_capacity = NonZeroUsize::new(config.max_entries).unwrap();
        let lru = Arc::new(RwLock::new(LruCache::new(lru_capacity)));

        let cleanup_task = if config.cleanup_interval_seconds > 0 {
            let cache_clone = cache.clone();
            let lru_clone = lru.clone();
            let interval = config.cleanup_interval_seconds;

            Some(tokio::spawn(async move {
                let mut interval = tokio::time::interval(Duration::from_secs(interval));
                loop {
                    interval.tick().await;
                    Self::cleanup_expired(&cache_clone, &lru_clone);
                }
            }))
        } else {
            None
        };

        Self {
            memory_cache: cache,
            lru_cache: lru,
            config,
            cleanup_task,
        }
    }

    pub fn get(&self, key: &str) -> Option<ProbeResult> {
        let now = current_timestamp();
        if let Some(entry) = self.memory_cache.get_mut(key) {
            let cached = entry.value();
            if now < cached.cached_at + cached.ttl_seconds {
                debug!("Cache hit for probe: {}", key);
                return Some(cached.result.clone());
            } else {
                debug!("Cache expired for probe: {}", key);
                drop(entry);
                self.memory_cache.remove(key);
            }
        }
        None
    }

    pub fn insert(&self, key: String, result: ProbeResult, ttl_seconds: Option<u64>) {
        let ttl = ttl_seconds.unwrap_or(self.config.default_ttl_seconds);
        let cached = CachedProbe {
            result,
            cached_at: current_timestamp(),
            ttl_seconds: ttl,
        };

        self.memory_cache.insert(key.clone(), cached);
        self.lru_cache.write().put(key, ());

        // Enforce max entries by evicting LRU
        if self.memory_cache.len() > self.config.max_entries {
            if let Some((lru_key, _)) = self.lru_cache.write().pop_lru() {
                self.memory_cache.remove(&lru_key);
            }
        }
    }

    pub fn invalidate(&self, key: &str) {
        self.memory_cache.remove(key);
        self.lru_cache.write().pop(key);
    }

    pub fn clear(&self) {
        self.memory_cache.clear();
        self.lru_cache.write().clear();
    }

    pub fn stats(&self) -> CacheStats {
        CacheStats {
            entries: self.memory_cache.len(),
            max_entries: self.config.max_entries,
        }
    }

    pub async fn persist(&self) -> Result<(), ScannerError> {
        if let Some(path) = &self.config.persist_path {
            let data: Vec<_> = self
                .memory_cache
                .iter()
                .map(|e| (e.key().clone(), e.value().clone()))
                .collect();
            let json = serde_json::to_vec(&data)?;
            tokio::fs::write(path, json).await?;
            info!("Persisted {} cache entries to {}", data.len(), path);
        }
        Ok(())
    }

    pub async fn load(&self) -> Result<(), ScannerError> {
        if let Some(path) = &self.config.persist_path {
            if tokio::fs::metadata(path).await.is_ok() {
                let json = tokio::fs::read(path).await?;
                let data: Vec<(String, CachedProbe)> = serde_json::from_slice(&json)?;
                let now = current_timestamp();
                let mut loaded = 0;

                for (key, entry) in data {
                    if now < entry.cached_at + entry.ttl_seconds {
                        self.memory_cache.insert(key.clone(), entry);
                        self.lru_cache.write().put(key, ());
                        loaded += 1;
                    }
                }
                info!("Loaded {} valid cache entries from disk", loaded);
            }
        }
        Ok(())
    }

    fn cleanup_expired(
        cache: &Arc<DashMap<String, CachedProbe>>,
        _lru: &Arc<RwLock<LruCache<String, ()>>>,
    ) {
        let _now = current_timestamp();
        let mut removed = 0;

        cache.retain(|_, entry| {
            if entry.is_expired() {
                removed += 1;
                false
            } else {
                true
            }
        });

        if removed > 0 {
            debug!("Cleaned up {} expired cache entries", removed);
        }
    }

    pub fn shutdown(mut self) {
        if let Some(task) = self.cleanup_task.take() {
            task.abort();
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CacheStats {
    pub entries: usize,
    pub max_entries: usize,
}

impl Default for ProbeCache {
    fn default() -> Self {
        Self::new(CacheConfig::default())
    }
}
