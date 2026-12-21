//! Async cache with TTL and LRU eviction.

use crate::Result;
use dashmap::DashMap;
use lru::LruCache;
use parking_lot::RwLock;
use serde::{Deserialize, Serialize};
use std::num::NonZeroUsize;
use std::sync::Arc;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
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
            max_entries: 10000,
            default_ttl_seconds: 300,
            cleanup_interval_seconds: 60,
            persist_path: None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CacheEntry<V> {
    pub value: V,
    pub created_at: u64,
    pub ttl_seconds: u64,
    pub access_count: u64,
    pub last_accessed: u64,
}

impl<V> CacheEntry<V> {
    pub fn new(value: V, ttl_seconds: u64) -> Self {
        let now = current_timestamp();
        Self {
            value,
            created_at: now,
            ttl_seconds,
            access_count: 0,
            last_accessed: now,
        }
    }

    pub fn is_expired(&self) -> bool {
        let now = current_timestamp();
        now >= self.created_at + self.ttl_seconds
    }

    pub fn touch(&mut self) {
        self.access_count += 1;
        self.last_accessed = current_timestamp();
    }
}

pub struct AsyncCache<K, V> {
    cache: Arc<DashMap<K, CacheEntry<V>>>,
    lru: Arc<RwLock<LruCache<K, ()>>>,
    config: CacheConfig,
    cleanup_task: Option<tokio::task::JoinHandle<()>>,
}

impl<K, V> AsyncCache<K, V>
where
    K: Eq + std::hash::Hash + Clone + Send + Sync + 'static,
    V: Clone + Send + Sync + 'static,
{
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
            cache,
            lru,
            config,
            cleanup_task,
        }
    }

    fn cleanup_expired(cache: &Arc<DashMap<K, CacheEntry<V>>>, lru: &Arc<RwLock<LruCache<K, ()>>>) {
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

        // Also clean LRU
        let _lru_guard = lru.write();
        // LRU doesn't have direct access to timestamps, so we rely on DashMap cleanup

        if removed > 0 {
            debug!("Cleaned up {} expired cache entries", removed);
        }
    }

    pub async fn get(&self, key: &K) -> Option<V> {
        // Remove the entry first so no DashMap shard guard is held while we
        // touch the LRU lock; re-insert it (fresh) when it is still valid.
        let Some((_k, mut entry)) = self.cache.remove(key) else {
            return None;
        };
        if entry.is_expired() {
            self.lru.write().pop(key);
            return None;
        }
        entry.touch();
        let value = entry.value.clone();
        self.cache.insert(key.clone(), entry);
        self.lru.write().put(key.clone(), ());
        Some(value)
    }

    pub async fn insert(&self, key: K, value: V, ttl_seconds: Option<u64>) {
        let ttl = ttl_seconds.unwrap_or(self.config.default_ttl_seconds);
        let entry = CacheEntry::new(value, ttl);

        self.cache.insert(key.clone(), entry);
        self.lru.write().put(key, ());

        // Enforce max entries by evicting LRU
        if self.cache.len() > self.config.max_entries {
            if let Some((lru_key, _)) = self.lru.write().pop_lru() {
                self.cache.remove(&lru_key);
            }
        }
    }

    pub async fn remove(&self, key: &K) -> Option<V> {
        self.lru.write().pop(key);
        self.cache.remove(key).map(|(_, e)| e.value)
    }

    pub async fn clear(&self) {
        self.cache.clear();
        self.lru.write().clear();
    }

    pub fn len(&self) -> usize {
        self.cache.len()
    }

    pub fn is_empty(&self) -> bool {
        self.cache.is_empty()
    }

    pub async fn stats(&self) -> CacheStats {
        CacheStats {
            entries: self.cache.len(),
            max_entries: self.config.max_entries,
        }
    }

    pub async fn persist(&self) -> Result<()>
    where
        K: Serialize,
        V: Serialize,
    {
        if let Some(path) = &self.config.persist_path {
            let data: Vec<_> = self
                .cache
                .iter()
                .map(|e| (e.key().clone(), e.value().clone()))
                .collect();
            let json = serde_json::to_vec(&data)?;
            tokio::fs::write(path, json).await?;
            info!("Persisted {} cache entries to {}", data.len(), path);
        }
        Ok(())
    }

    pub async fn load(&self) -> Result<()>
    where
        K: serde::de::DeserializeOwned,
        V: serde::de::DeserializeOwned,
    {
        if let Some(path) = &self.config.persist_path {
            if tokio::fs::metadata(path).await.is_ok() {
                let json = tokio::fs::read(path).await?;
                let data: Vec<(K, CacheEntry<V>)> = serde_json::from_slice(&json)?;
                let now = current_timestamp();
                let mut loaded = 0;

                for (key, entry) in data {
                    if now < entry.created_at + entry.ttl_seconds {
                        self.cache.insert(key.clone(), entry);
                        self.lru.write().put(key, ());
                        loaded += 1;
                    }
                }
                info!("Loaded {} valid cache entries from disk", loaded);
            }
        }
        Ok(())
    }

    pub fn shutdown(mut self) {
        if let Some(task) = self.cleanup_task.take() {
            task.abort();
        }
    }
}

impl<K, V> Drop for AsyncCache<K, V> {
    fn drop(&mut self) {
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

fn current_timestamp() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}
