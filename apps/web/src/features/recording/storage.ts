// Store upload metadata and device recordings separately from the World cache.
export async function stored<T>(key: string, value?: T | null): Promise<T | undefined> {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open('mosaic-recordings', 1);
    open.onupgradeneeded = () => open.result.createObjectStore('records');
    open.onerror = () => reject(open.error);
    open.onsuccess = () => {
      const db = open.result;
      const tx = db.transaction('records', value === undefined ? 'readonly' : 'readwrite');
      const store = tx.objectStore('records');
      const request =
        value === undefined
          ? store.get(key)
          : value === null
            ? store.delete(key)
            : store.put(value, key);
      tx.oncomplete = () => resolve(request.result as T | undefined);
      tx.onabort = () => reject(tx.error);
      db.close();
    };
  });
}
