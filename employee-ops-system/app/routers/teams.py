"""
routers/teams.py — Team CRUD: list, create, edit (name, lead, add/remove members).
"""

from datetime import date
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.database import get_db
from app import models
from app.auth import require_login
from app.templates_config import templates
from app.services.listing import apply_sort

router = APIRouter(prefix="/teams", tags=["teams"])


def _active_employees(db: Session) -> list[models.Employee]:
    return (
        db.query(models.Employee)
        .filter_by(status=models.EmployeeStatus.active)
        .order_by(models.Employee.name)
        .all()
    )


def _current_memberships(db: Session, team_id: int) -> list[models.TeamMembership]:
    return (
        db.query(models.TeamMembership)
        .filter_by(team_id=team_id, to_date=None)
        .all()
    )


def _edit_context(
    db: Session,
    team: models.Team,
    error: str | None = None,
) -> dict:
    members = _current_memberships(db, team.id)
    member_ids = {m.employee_id for m in members}
    available = [e for e in _active_employees(db) if e.id not in member_ids]
    return {
        "team": team,
        "employees": _active_employees(db),
        "current_members": members,
        "available_employees": available,
        "error": error,
    }


def _ensure_member(db: Session, team_id: int, employee_id: int, as_of: date) -> bool:
    """Make employee a current member of team_id. Returns True if a new row was added."""
    open_on_this = (
        db.query(models.TeamMembership)
        .filter_by(team_id=team_id, employee_id=employee_id, to_date=None)
        .first()
    )
    if open_on_this:
        return False

    # One current team at a time — close any other open membership.
    db.query(models.TeamMembership).filter_by(
        employee_id=employee_id, to_date=None,
    ).update({"to_date": as_of})

    db.add(models.TeamMembership(
        employee_id=employee_id,
        team_id=team_id,
        from_date=as_of,
    ))
    return True


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse, include_in_schema=False)
async def team_list(
    request: Request,
    q: str = "",
    sort: str = "name_asc",
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    query = db.query(models.Team)
    if q.strip():
        query = query.filter(models.Team.name.ilike(f"%{q.strip()}%"))
    teams = apply_sort(query, models.Team, sort).all()
    return templates.TemplateResponse("team_list.html", {
        "request": request,
        "teams": teams,
        "filters": {"q": q, "sort": sort},
    })


@router.get("/new", response_class=HTMLResponse)
async def new_team_form(
    request: Request,
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    return templates.TemplateResponse("team_form.html", {
        "request": request, "team": None, "employees": _active_employees(db),
        "current_members": [], "available_employees": [], "error": None,
    })


@router.post("/new")
async def create_team(
    request: Request,
    name: str = Form(...),
    team_lead_id: int | None = Form(None),
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    if db.query(models.Team).filter_by(name=name).first():
        return templates.TemplateResponse("team_form.html", {
            "request": request, "team": None, "employees": _active_employees(db),
            "current_members": [], "available_employees": [],
            "error": f"Team '{name}' already exists.",
        }, status_code=400)

    lead_id = team_lead_id or None
    if lead_id and not db.get(models.Employee, lead_id):
        lead_id = None

    team = models.Team(name=name, team_lead_id=lead_id)
    db.add(team)
    db.flush()

    if lead_id:
        _ensure_member(db, team.id, lead_id, date.today())

    db.commit()
    request.session["_flash_success"] = f"Team '{team.name}' created."
    return RedirectResponse(f"/teams/{team.id}/edit", status_code=302)


@router.get("/{team_id}", response_class=HTMLResponse)
async def team_detail(
    team_id: int,
    request: Request,
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    team = db.query(models.Team).filter_by(id=team_id).first()
    if not team:
        return RedirectResponse("/teams", status_code=302)

    current_members = _current_memberships(db, team_id)
    past_members = (
        db.query(models.TeamMembership)
        .filter(models.TeamMembership.team_id == team_id, models.TeamMembership.to_date != None)
        .order_by(models.TeamMembership.to_date.desc())
        .all()
    )

    return templates.TemplateResponse("team_detail.html", {
        "request": request, "team": team,
        "current_members": current_members, "past_members": past_members,
        "all_active_employees": _active_employees(db),
        "today": date.today(),
    })


@router.get("/{team_id}/edit", response_class=HTMLResponse)
async def edit_team_form(
    team_id: int,
    request: Request,
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    team = db.query(models.Team).filter_by(id=team_id).first()
    if not team:
        return RedirectResponse("/teams", status_code=302)
    ctx = _edit_context(db, team)
    ctx["request"] = request
    return templates.TemplateResponse("team_form.html", ctx)


@router.post("/{team_id}/edit")
async def update_team(
    team_id: int,
    request: Request,
    name: str = Form(...),
    team_lead_id: int | None = Form(None),
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    team = db.query(models.Team).filter_by(id=team_id).first()
    if not team:
        return RedirectResponse("/teams", status_code=302)

    conflict = db.query(models.Team).filter(
        models.Team.name == name, models.Team.id != team_id
    ).first()
    if conflict:
        ctx = _edit_context(db, team, error=f"Team '{name}' already exists.")
        ctx["request"] = request
        return templates.TemplateResponse("team_form.html", ctx, status_code=400)

    lead_id = team_lead_id or None
    if lead_id and not db.get(models.Employee, lead_id):
        request.session["_flash_error"] = "Selected team lead was not found."
        return RedirectResponse(f"/teams/{team_id}/edit", status_code=302)

    team.name = name
    team.team_lead_id = lead_id

    # Lead should be on the team so project roster / perceptions stay consistent.
    if lead_id:
        added = _ensure_member(db, team.id, lead_id, date.today())
        if added:
            request.session["_flash_success"] = (
                f"Team updated. {db.get(models.Employee, lead_id).name} set as lead and added as a member."
            )
        else:
            request.session["_flash_success"] = "Team name and lead saved."
    else:
        request.session["_flash_success"] = "Team updated (no lead assigned)."

    db.commit()
    return RedirectResponse(f"/teams/{team_id}", status_code=302)


@router.post("/{team_id}/add-member")
async def add_team_member(
    team_id: int,
    request: Request,
    employee_id: int = Form(...),
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    team = db.query(models.Team).filter_by(id=team_id).first()
    if not team:
        return RedirectResponse("/teams", status_code=302)

    emp = db.get(models.Employee, employee_id)
    if not emp or emp.status != models.EmployeeStatus.active:
        request.session["_flash_error"] = "Employee not found or inactive."
        return RedirectResponse(f"/teams/{team_id}/edit", status_code=302)

    added = _ensure_member(db, team_id, employee_id, date.today())
    db.commit()
    if added:
        request.session["_flash_success"] = f"{emp.name} added to {team.name}."
    else:
        request.session["_flash_success"] = f"{emp.name} is already on {team.name}."
    return RedirectResponse(f"/teams/{team_id}/edit", status_code=302)


@router.post("/{team_id}/remove-member/{membership_id}")
async def remove_team_member(
    team_id: int,
    membership_id: int,
    request: Request,
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    team = db.query(models.Team).filter_by(id=team_id).first()
    if not team:
        return RedirectResponse("/teams", status_code=302)

    m = db.query(models.TeamMembership).filter_by(
        id=membership_id, team_id=team_id,
    ).first()
    if not m or m.to_date:
        request.session["_flash_error"] = "That membership is no longer active."
        return RedirectResponse(f"/teams/{team_id}/edit", status_code=302)

    emp_name = m.employee.name if m.employee else "Employee"
    emp_id = m.employee_id
    m.to_date = date.today()

    # If they were the team lead, clear the lead so the UI stays accurate.
    if team.team_lead_id == emp_id:
        team.team_lead_id = None
        request.session["_flash_success"] = (
            f"{emp_name} removed from {team.name}. Team lead cleared (they were the lead)."
        )
    else:
        request.session["_flash_success"] = f"{emp_name} removed from {team.name}."

    # Stay on the page the user came from (edit vs detail).
    referer = request.headers.get("referer") or ""
    back = f"/teams/{team_id}/edit" if "/edit" in referer else f"/teams/{team_id}"
    db.commit()
    return RedirectResponse(back, status_code=302)
