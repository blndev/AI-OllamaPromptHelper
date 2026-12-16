"""Prompt extraction and Markdown library endpoints (see README.md section 9)."""
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.config import load_config
from app.services.markdown_exporter import (
    ExtractedPrompt,
    LibraryEntry,
    delete_library_entry,
    export_prompts,
    list_topics,
    parse_prompts,
    read_library,
    update_library_entry,
)

router = APIRouter()


class ExtractRequest(BaseModel):
    topic: str
    text: str


class ExtractResponse(BaseModel):
    extracted: list[ExtractedPrompt]


class LibraryResponse(BaseModel):
    entries: list[LibraryEntry]


class TopicsResponse(BaseModel):
    topics: list[str]


class UpdateLibraryEntryRequest(BaseModel):
    topic: str
    index: int = Field(ge=0)
    type: str
    description: str
    prompt: str
    rating: int | None = Field(default=None, ge=1, le=5)
    notes: str = ""


class UpdateLibraryEntryResponse(BaseModel):
    entry: LibraryEntry


@router.post("/api/prompts/extract", response_model=ExtractResponse)
def extract_prompts(request: ExtractRequest) -> ExtractResponse:
    config = load_config()
    prompts = parse_prompts(request.text)
    if prompts:
        try:
            export_prompts(config.outputFolder, request.topic, prompts)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid topic") from exc
    return ExtractResponse(extracted=prompts)


@router.get("/api/prompts/library", response_model=LibraryResponse)
def get_library(topic: str) -> LibraryResponse:
    config = load_config()
    try:
        entries = read_library(config.outputFolder, topic)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid topic") from exc
    return LibraryResponse(entries=entries)


@router.get("/api/prompts/topics", response_model=TopicsResponse)
def get_topics() -> TopicsResponse:
    config = load_config()
    return TopicsResponse(topics=list_topics(config.outputFolder))


@router.put("/api/prompts/library/entry", response_model=UpdateLibraryEntryResponse)
def update_prompt_library_entry(
    request: UpdateLibraryEntryRequest,
) -> UpdateLibraryEntryResponse:
    config = load_config()
    entry = LibraryEntry(
        index=request.index,
        type=request.type,
        description=request.description,
        prompt=request.prompt,
        rating=request.rating,
        notes=request.notes,
    )
    try:
        updated = update_library_entry(config.outputFolder, request.topic, request.index, entry)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid topic or prompt entry") from exc
    except IndexError as exc:
        raise HTTPException(status_code=404, detail="Prompt entry not found") from exc
    return UpdateLibraryEntryResponse(entry=updated)


@router.delete("/api/prompts/library/entry")
def delete_prompt_library_entry(topic: str, index: int = Query(ge=0)) -> dict[str, bool]:
    config = load_config()
    try:
        delete_library_entry(config.outputFolder, topic, index)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid topic") from exc
    except IndexError as exc:
        raise HTTPException(status_code=404, detail="Prompt entry not found") from exc
    return {"deleted": True}
