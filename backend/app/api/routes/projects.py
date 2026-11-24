from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user, owned_project
from app.core.db import get_db
from app.models.orm import Document, Project, User
from app.schemas.api import ProjectIn, ProjectOut

router = APIRouter(prefix="/projects", tags=["projects"])


def _out(db: Session, p: Project) -> ProjectOut:
    n = db.scalar(select(func.count()).select_from(Document).where(Document.project_id == p.id, Document.user_id == p.user_id)) or 0
    return ProjectOut(id=p.id, name=p.name, description=p.description, created_at=p.created_at, updated_at=p.updated_at, document_count=n)


@router.post("", response_model=ProjectOut, status_code=201)
def create_project(body: ProjectIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> ProjectOut:
    p = Project(user_id=user.id, name=body.name.strip(), description=body.description)
    db.add(p)
    db.commit()
    db.refresh(p)
    return _out(db, p)


@router.get("", response_model=list[ProjectOut])
def list_projects(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[ProjectOut]:
    rows = db.scalars(select(Project).where(Project.user_id == user.id).order_by(Project.created_at.desc()))
    return [_out(db, p) for p in rows]


@router.get("/{project_id}", response_model=ProjectOut)
def get_project(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> ProjectOut:
    return _out(db, owned_project(db, user, project_id))


@router.patch("/{project_id}", response_model=ProjectOut)
def update_project(project_id: uuid.UUID, body: ProjectIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> ProjectOut:
    p = owned_project(db, user, project_id)
    p.name, p.description = body.name.strip(), body.description
    db.commit()
    db.refresh(p)
    return _out(db, p)


@router.delete("/{project_id}", status_code=204)
def delete_project(project_id: uuid.UUID, user: User = Depends(current_user), db: Session = Depends(get_db)) -> Response:
    db.delete(owned_project(db, user, project_id))
    db.commit()
    return Response(status_code=204)
