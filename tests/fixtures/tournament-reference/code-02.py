from collections import OrderedDict
class LRUCache:
    def __init__(self, capacity):
        if capacity <= 0: raise ValueError("capacity")
        self.c, self.d = capacity, OrderedDict()
    def get(self, k):
        if k not in self.d: return None
        self.d.move_to_end(k); return self.d[k]
    def put(self, k, v):
        self.d[k] = v; self.d.move_to_end(k)
        if len(self.d) > self.c: self.d.popitem(last=False)
    def peek(self, k): return self.d.get(k)
    def __len__(self): return len(self.d)
