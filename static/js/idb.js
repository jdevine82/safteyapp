// Tiny IndexedDB wrapper. Stores: kv (cached data, drafts), blobs (photos), outbox (Take 5s waiting to upload).
const DB_NAME = "b2b-safety";
let dbp;

function open() {
  if (!dbp) {
    dbp = new Promise((resolve, reject) => {
      const r = indexedDB.open(DB_NAME, 1);
      r.onupgradeneeded = () => {
        const db = r.result;
        for (const s of ["kv", "blobs", "outbox"]) if (!db.objectStoreNames.contains(s)) db.createObjectStore(s);
      };
      r.onsuccess = () => resolve(r.result);
      r.onerror = () => reject(r.error);
    });
  }
  return dbp;
}

async function tx(store, mode, fn) {
  const db = await open();
  return new Promise((resolve, reject) => {
    const t = db.transaction(store, mode);
    const s = t.objectStore(store);
    const req = fn(s);
    t.oncomplete = () => resolve(req && req.result);
    t.onerror = () => reject(t.error);
    t.onabort = () => reject(t.error);
  });
}

export const idb = {
  get: (store, key) => tx(store, "readonly", (s) => s.get(key)),
  set: (store, key, val) => tx(store, "readwrite", (s) => s.put(val, key)),
  del: (store, key) => tx(store, "readwrite", (s) => s.delete(key)),
  all: (store) => tx(store, "readonly", (s) => s.getAll()),
  keys: (store) => tx(store, "readonly", (s) => s.getAllKeys()),
  clear: (store) => tx(store, "readwrite", (s) => s.clear()),
};
