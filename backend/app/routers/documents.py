from uuid import UUID

from fastapi import APIRouter, Response, UploadFile, status

from app.dependencies import DocumentServiceDep
from app.models import Document
from app.schemas import DocumentResponse


router = APIRouter(prefix='/documents', tags=['documents'])


@router.post('', response_model=DocumentResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_document(file: UploadFile, service: DocumentServiceDep) -> Document:
    return await service.upload(file)


@router.get('', response_model=list[DocumentResponse])
async def list_documents(service: DocumentServiceDep) -> list[Document]:
    return await service.repository.list_documents()


@router.get('/{document_id}', response_model=DocumentResponse)
async def get_document(document_id: UUID, service: DocumentServiceDep) -> Document:
    return await service.repository.get(document_id)


@router.delete('/{document_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(document_id: UUID, service: DocumentServiceDep) -> Response:
    await service.delete(document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
