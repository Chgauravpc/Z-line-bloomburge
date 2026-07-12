from fastapi import APIRouter

from server.cache import cache
from server.models import NewsItem

router = APIRouter()


@router.get("/api/news", response_model=list[NewsItem])
def get_news():
    return cache.get("news") or []
