from fastapi import APIRouter

from app.dependencies import OllamaClientDep
from app.schemas import ModelsResponse
from app.services.models import ModelService


router = APIRouter(tags=["models"])


@router.get("/models", response_model=ModelsResponse)
async def list_models(client: OllamaClientDep) -> ModelsResponse:
    return await ModelService(client).list_models()
