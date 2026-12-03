import threading, time
from concurrent.futures import ThreadPoolExecutor

class RateGate:
    def __init__(self, interval):
        self.interval=interval; self.next=0; self.lock=threading.Lock()
    def wait(self):
        while True:
            with self.lock:
                delay=self.next-time.monotonic()
                if delay<=0:
                    self.next=time.monotonic()+self.interval; return
            time.sleep(delay)
    def pause(self, seconds):
        with self.lock: self.next=max(self.next,time.monotonic()+seconds)

def batches(items, workers, fn):
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i in range(0,len(items),workers):
            futures=[pool.submit(fn,x) for x in items[i:i+workers]]
            for f in futures: yield f.result()
