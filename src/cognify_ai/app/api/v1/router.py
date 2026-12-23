from fastapi import APIRouter

from .file_router import router as file_router

router = APIRouter()

router.include_router(file_router, tags=["Files"])