import time
from collections import defaultdict, deque
from typing import Deque, Dict
from fastapi import HTTPException, Request, status


def get_client_ip(request: Request) -> str:
    cf_ip = request.headers.get("cf-connecting-ip")
    if cf_ip:
        return cf_ip.strip()
    x_fwd = request.headers.get("x-forwarded-for")
    if x_fwd:
        return x_fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """
    Limitador de peticiones en memoria por ventana deslizante (Sliding Window).
    Ligero, sin dependencias externas y compatible con Cloudflare Tunnel / proxies.
    """

    _buckets: Dict[str, Deque[float]] = defaultdict(deque)

    def __init__(self, max_requests: int, window_seconds: int, scope: str = "default"):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.scope = scope

    async def __call__(self, request: Request) -> None:
        now = time.monotonic()
        ip = get_client_ip(request)
        key = f"{self.scope}:{ip}"
        bucket = self._buckets[key]

        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

        if len(bucket) >= self.max_requests:
            retry_after = max(1, int(self.window_seconds - (now - bucket[0])))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Demasiadas solicitudes. Por favor intenta nuevamente en {retry_after} segundos.",
                headers={"Retry-After": str(retry_after)},
            )

        bucket.append(now)

    @classmethod
    def reset_all(cls) -> None:
        cls._buckets.clear()
