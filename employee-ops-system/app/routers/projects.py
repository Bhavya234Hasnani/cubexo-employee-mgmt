"""
routers/projects.py — Project CRUD: list, create, edit, status change,
                      view/add/end assignments from the project page.
                      Team + Pilot (required) and Co-pilots (optional, multi)
                      are set on create/edit so assignment stays in Projects.
"""

from datetime import date
from decimal import Decimal
from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app import models
from app.auth import require_login
from app.templates_config import templates
from app.services import cost_analysis, analytics
from app.services.listing import apply_sort
from app.services.notifications import load_smtp_config, notify_project_assignment

router = APIRouter(prefix="/projects", tags=["projects"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _close_assignment(db: Session, assignment: models.EmployeeProjectAssignment | None, to_date: date) -> None:
    if assignment and not assignment.to_date:
        assignment.to_date = to_date


def _notify_assignment(
    db: Session,
    background_tasks: BackgroundTasks,
    request: Request,
    emp: models.Employee,
    project: models.Project,
    role_label: str,
    from_date: date,
) -> None:
    cfg = load_smtp_config(db)
    if not cfg.enabled:
        return
    if emp.email and "@" in emp.email:
        background_tasks.add_task(
            notify_project_assignment, cfg, emp.email, emp.name,
            project.name, project.client, role_label, from_date,
        )
        request.session["_flash_success"] = f"Assigned. Notification sent to {emp.email}."
    else:
        request.session["_flash_error"] = (
            f"Assigned — {emp.name} has no valid email, so no notification was sent."
        )


def _active_team_members(db: Session, team_id: int) -> list[models.Employee]:
    return (
        db.query(models.Employee)
        .join(
            models.TeamMembership,
            (models.TeamMembership.employee_id == models.Employee.id)
            & (models.TeamMembership.to_date == None),
        )
        .filter(
            models.TeamMembership.team_id == team_id,
            models.Employee.status == models.EmployeeStatus.active,
        )
        .order_by(models.Employee.name)
        .all()
    )


def _parse_copilot_ids(raw: list[int] | None) -> list[int]:
    if not raw:
        return []
    # Preserve order, drop duplicates
    seen: set[int] = set()
    out: list[int] = []
    for cid in raw:
        if cid not in seen:
            seen.add(cid)
            out.append(cid)
    return out


async def _copilot_ids_from_request(request: Request) -> list[int]:
    """Read co_pilot_ids from the form. A single checkbox arrives as a bare
    string (not a list), so we use getlist instead of Form(list[int])."""
    form = await request.form()
    return _parse_copilot_ids([
        int(v) for v in form.getlist("co_pilot_ids") if str(v).isdigit()
    ])


def _validate_team_roster(
    db: Session,
    team_id: int,
    pilot_id: int,
    co_pilot_ids: list[int],
) -> str | None:
    team = db.get(models.Team, team_id)
    if not team:
        return "Selected team was not found."

    member_ids = {e.id for e in _active_team_members(db, team_id)}
    if not member_ids:
        return "The selected team has no active members. Add members first."

    if pilot_id not in member_ids:
        return "Pilot must be a current active member of the selected team."

    for cid in co_pilot_ids:
        if cid == pilot_id:
            return "Pilot and Co-pilot must be different people."
        if cid not in member_ids:
            return "Each Co-pilot must be a current active member of the selected team."
    return None


def _set_pilot(
    db: Session,
    project: models.Project,
    employee_id: int,
    from_date: date,
) -> models.Employee | None:
    """Close any open pilot, promote employee to pilot (closing their open co-pilot if any).

    Returns the employee when a new pilot row was created; None if unchanged.
    """
    current_pilot = (
        db.query(models.EmployeeProjectAssignment)
        .filter_by(
            project_id=project.id,
            role_type=models.ProjectRoleType.pilot,
            to_date=None,
        )
        .first()
    )
    if current_pilot and current_pilot.employee_id == employee_id:
        return None

    _close_assignment(db, current_pilot, from_date)

    open_copilot = (
        db.query(models.EmployeeProjectAssignment)
        .filter_by(
            project_id=project.id,
            employee_id=employee_id,
            role_type=models.ProjectRoleType.co_pilot,
            to_date=None,
        )
        .first()
    )
    _close_assignment(db, open_copilot, from_date)

    db.add(models.EmployeeProjectAssignment(
        employee_id=employee_id,
        project_id=project.id,
        role_on_project="Pilot",
        role_type=models.ProjectRoleType.pilot,
        from_date=from_date,
    ))
    return db.get(models.Employee, employee_id)


def _sync_copilots(
    db: Session,
    project: models.Project,
    co_pilot_ids: list[int],
    from_date: date,
) -> list[models.Employee]:
    """Make open co-pilots match co_pilot_ids (close removed, add missing)."""
    open_rows = (
        db.query(models.EmployeeProjectAssignment)
        .filter_by(
            project_id=project.id,
            role_type=models.ProjectRoleType.co_pilot,
            to_date=None,
        )
        .all()
    )
    open_by_emp = {a.employee_id: a for a in open_rows}
    wanted = set(co_pilot_ids)

    for emp_id, row in open_by_emp.items():
        if emp_id not in wanted:
            _close_assignment(db, row, from_date)

    newly_assigned: list[models.Employee] = []
    for emp_id in co_pilot_ids:
        if emp_id in open_by_emp:
            continue
        db.add(models.EmployeeProjectAssignment(
            employee_id=emp_id,
            project_id=project.id,
            role_on_project="Co-pilot",
            role_type=models.ProjectRoleType.co_pilot,
            from_date=from_date,
        ))
        emp = db.get(models.Employee, emp_id)
        if emp:
            newly_assigned.append(emp)
    return newly_assigned


def _form_context(
    db: Session,
    project: models.Project | None = None,
    error: str | None = None,
    form_data: dict | None = None,
) -> dict:
    teams = db.query(models.Team).order_by(models.Team.name).all()
    form_data = form_data or {}
    team_id = form_data.get("team_id")
    if team_id is None and project is not None:
        team_id = project.team_id

    pilot_id = form_data.get("pilot_id")
    co_pilot_ids = form_data.get("co_pilot_ids")
    if project is not None and "pilot_id" not in form_data:
        current_pilot = next(
            (a for a in project.assignments
             if a.role_type == models.ProjectRoleType.pilot and not a.to_date),
            None,
        )
        pilot_id = current_pilot.employee_id if current_pilot else None
        co_pilot_ids = [
            a.employee_id for a in project.assignments
            if a.role_type == models.ProjectRoleType.co_pilot and not a.to_date
        ]

    team_members: list[models.Employee] = []
    if team_id:
        team_members = _active_team_members(db, int(team_id))

    return {
        "project": project,
        "error": error,
        "teams": teams,
        "team_members": team_members,
        "selected_team_id": int(team_id) if team_id else None,
        "selected_pilot_id": int(pilot_id) if pilot_id else None,
        "selected_copilot_ids": [int(x) for x in (co_pilot_ids or [])],
        "form_data": form_data,
    }


# ---------------------------------------------------------------------------
# List / create / detail / edit
# ---------------------------------------------------------------------------

@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse, include_in_schema=False)
async def project_list(
    request: Request,
    status: str = "active",
    q: str = "",
    sort: str = "name_asc",
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    query = db.query(models.Project).options(joinedload(models.Project.team))
    if status in ("active", "completed", "on_hold"):
        query = query.filter(models.Project.status == status)
    if q.strip():
        term = f"%{q.strip()}%"
        query = query.filter(
            (models.Project.name.ilike(term)) | (models.Project.client.ilike(term))
        )
    projects = apply_sort(query, models.Project, sort).all()
    return templates.TemplateResponse("project_list.html", {
        "request": request,
        "projects": projects,
        "current_status": status,
        "filters": {"q": q, "sort": sort, "status": status},
    })


@router.get("/team-roster", response_class=HTMLResponse)
async def team_roster_partial(
    request: Request,
    team_id: str = "",
    pilot_id: str = "",
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    """HTMX partial: pilot select + co-pilot checklist for a team."""
    tid = int(team_id) if team_id.isdigit() else None
    pid = int(pilot_id) if pilot_id.isdigit() else None
    # co_pilot_ids may be repeated query params
    raw_cps = request.query_params.getlist("co_pilot_ids")
    selected_cps = [int(x) for x in raw_cps if x.isdigit()]
    members = _active_team_members(db, tid) if tid else []
    return templates.TemplateResponse("partials/project_team_roster.html", {
        "request": request,
        "team_members": members,
        "selected_team_id": tid,
        "selected_pilot_id": pid,
        "selected_copilot_ids": selected_cps,
    })


@router.get("/new", response_class=HTMLResponse)
async def new_project_form(
    request: Request,
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    ctx = _form_context(db)
    ctx["request"] = request
    return templates.TemplateResponse("project_form.html", ctx)


@router.post("/new")
async def create_project(
    request: Request,
    background_tasks: BackgroundTasks,
    name: str = Form(...),
    client: str = Form(...),
    status: str = Form("active"),
    start_date: date = Form(...),
    end_date: date | None = Form(None),
    monthly_income: Decimal | None = Form(None),
    tds_rate: Decimal | None = Form(None),
    gst_applicable: str | None = Form(None),
    team_id: int = Form(...),
    pilot_id: int = Form(...),
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    co_pilot_ids = await _copilot_ids_from_request(request)
    err = _validate_team_roster(db, team_id, pilot_id, co_pilot_ids)
    if err:
        request.session["_flash_error"] = err
        return RedirectResponse("/projects/new", status_code=302)

    project = models.Project(
        name=name, client=client,
        status=models.ProjectStatus(status),
        start_date=start_date, end_date=end_date,
        team_id=team_id,
        tds_rate=tds_rate,
        gst_applicable=gst_applicable is not None,
    )
    db.add(project)
    db.flush()

    if monthly_income is not None:
        db.add(models.ProjectIncomeHistory(
            project_id=project.id, monthly_income=monthly_income, effective_from=start_date,
        ))

    pilot = _set_pilot(db, project, pilot_id, start_date)
    new_cps = _sync_copilots(db, project, co_pilot_ids, start_date)
    db.commit()

    if pilot:
        _notify_assignment(db, background_tasks, request, pilot, project, "Pilot", start_date)
    for emp in new_cps:
        _notify_assignment(db, background_tasks, request, emp, project, "Co-pilot", start_date)

    return RedirectResponse(f"/projects/{project.id}", status_code=302)


@router.get("/{project_id}", response_class=HTMLResponse)
async def project_detail(
    project_id: int,
    request: Request,
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    project = (
        db.query(models.Project)
        .options(joinedload(models.Project.team))
        .filter_by(id=project_id)
        .first()
    )
    if not project:
        return RedirectResponse("/projects", status_code=302)

    assignments = (
        db.query(models.EmployeeProjectAssignment)
        .filter_by(project_id=project_id)
        .order_by(models.EmployeeProjectAssignment.from_date.desc())
        .all()
    )
    current_pilot = next(
        (a for a in assignments
         if a.role_type == models.ProjectRoleType.pilot and not a.to_date),
        None,
    )
    copilot_history = [
        a for a in assignments if a.role_type == models.ProjectRoleType.co_pilot
    ]
    # Prefer team roster for role pickers; fall back to all active employees.
    if project.team_id:
        active_employees = _active_team_members(db, project.team_id)
    else:
        active_employees = (
            db.query(models.Employee)
            .filter_by(status=models.EmployeeStatus.active)
            .order_by(models.Employee.name)
            .all()
        )

    income_history = sorted(project.income_history, key=lambda r: r.effective_from, reverse=True)

    return templates.TemplateResponse("project_detail.html", {
        "request": request, "project": project,
        "assignments": assignments,
        "current_pilot": current_pilot,
        "copilot_history": copilot_history,
        "active_employees": active_employees,
        "today": date.today(),
        "ProjectStatus": models.ProjectStatus,
        "cost_snapshot": cost_analysis.project_current_snapshot(db, project),
        "cost_lifetime": cost_analysis.project_lifetime(db, project),
        "income_history": income_history,
        "current_gst_rate": cost_analysis.get_current_gst_rate(db),
        "project_charts": analytics.project_charts(db, project),
    })


@router.get("/{project_id}/edit", response_class=HTMLResponse)
async def edit_project_form(
    project_id: int,
    request: Request,
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    project = (
        db.query(models.Project)
        .options(joinedload(models.Project.assignments))
        .filter_by(id=project_id)
        .first()
    )
    if not project:
        return RedirectResponse("/projects", status_code=302)
    ctx = _form_context(db, project=project)
    ctx["request"] = request
    return templates.TemplateResponse("project_form.html", ctx)


@router.post("/{project_id}/edit")
async def update_project(
    project_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    name: str = Form(...),
    client: str = Form(...),
    status: str = Form(...),
    start_date: date = Form(...),
    end_date: date | None = Form(None),
    tds_rate: Decimal | None = Form(None),
    gst_applicable: str | None = Form(None),
    team_id: int = Form(...),
    pilot_id: int = Form(...),
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    project = (
        db.query(models.Project)
        .options(joinedload(models.Project.assignments))
        .filter_by(id=project_id)
        .first()
    )
    if not project:
        return RedirectResponse("/projects", status_code=302)

    co_pilot_ids = await _copilot_ids_from_request(request)
    err = _validate_team_roster(db, team_id, pilot_id, co_pilot_ids)
    if err:
        request.session["_flash_error"] = err
        return RedirectResponse(f"/projects/{project_id}/edit", status_code=302)

    project.name = name
    project.client = client
    project.status = models.ProjectStatus(status)
    project.start_date = start_date
    project.end_date = end_date
    project.team_id = team_id
    project.tds_rate = tds_rate
    project.gst_applicable = gst_applicable is not None

    # Role changes take effect today (keeps history intact).
    as_of = date.today()
    pilot = _set_pilot(db, project, pilot_id, as_of)
    new_cps = _sync_copilots(db, project, co_pilot_ids, as_of)
    db.commit()

    if pilot:
        _notify_assignment(db, background_tasks, request, pilot, project, "Pilot", as_of)
    for emp in new_cps:
        _notify_assignment(db, background_tasks, request, emp, project, "Co-pilot", as_of)

    return RedirectResponse(f"/projects/{project_id}", status_code=302)


# ---------------------------------------------------------------------------
# Income history
# ---------------------------------------------------------------------------

@router.post("/{project_id}/update-income")
async def update_income(
    project_id: int,
    monthly_income: Decimal = Form(...),
    effective_from: date = Form(...),
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    cost_analysis.record_income_change(db, project_id, monthly_income, effective_from)
    return RedirectResponse(f"/projects/{project_id}", status_code=302)


# ---------------------------------------------------------------------------
# Employee assignments (add / end) directly from the project page
# ---------------------------------------------------------------------------

@router.post("/{project_id}/assign-employee")
async def assign_employee_to_project(
    project_id: int,
    background_tasks: BackgroundTasks,
    request: Request,
    employee_id: int = Form(...),
    role_on_project: str = Form(...),
    from_date: date = Form(...),
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    project = db.query(models.Project).filter_by(id=project_id).first()
    if not project:
        return RedirectResponse("/projects", status_code=302)

    emp = db.get(models.Employee, employee_id)
    if not emp:
        request.session["_flash_error"] = "Employee not found."
        return RedirectResponse(f"/projects/{project_id}", status_code=302)

    db.add(models.EmployeeProjectAssignment(
        employee_id=employee_id,
        project_id=project_id,
        role_on_project=role_on_project,
        role_type=models.ProjectRoleType.member,
        from_date=from_date,
    ))
    db.commit()

    _notify_assignment(db, background_tasks, request, emp, project, role_on_project, from_date)
    return RedirectResponse(f"/projects/{project_id}", status_code=302)


@router.post("/{project_id}/end-assignment/{assignment_id}")
async def end_project_assignment(
    project_id: int,
    assignment_id: int,
    to_date: date = Form(...),
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    a = db.query(models.EmployeeProjectAssignment).filter_by(
        id=assignment_id, project_id=project_id
    ).first()
    _close_assignment(db, a, to_date)
    db.commit()
    return RedirectResponse(f"/projects/{project_id}", status_code=302)


# ---------------------------------------------------------------------------
# Pilot / Co-pilot roles (detail-page actions)
# ---------------------------------------------------------------------------

@router.post("/{project_id}/set-pilot")
@router.post("/{project_id}/set-owner")  # legacy alias
async def set_pilot(
    project_id: int,
    background_tasks: BackgroundTasks,
    request: Request,
    employee_id: int = Form(...),
    from_date: date = Form(...),
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    project = db.query(models.Project).filter_by(id=project_id).first()
    if not project:
        return RedirectResponse("/projects", status_code=302)

    emp = db.get(models.Employee, employee_id)
    if not emp:
        request.session["_flash_error"] = "Employee not found."
        return RedirectResponse(f"/projects/{project_id}", status_code=302)

    if project.team_id:
        member_ids = {e.id for e in _active_team_members(db, project.team_id)}
        if employee_id not in member_ids:
            request.session["_flash_error"] = "Pilot must be a current member of the project's team."
            return RedirectResponse(f"/projects/{project_id}", status_code=302)

    emp = _set_pilot(db, project, employee_id, from_date)
    db.commit()

    if emp:
        _notify_assignment(db, background_tasks, request, emp, project, "Pilot", from_date)
    return RedirectResponse(f"/projects/{project_id}", status_code=302)


@router.post("/{project_id}/add-copilot")
@router.post("/{project_id}/add-shadow")  # legacy alias
async def add_copilot(
    project_id: int,
    background_tasks: BackgroundTasks,
    request: Request,
    employee_id: int = Form(...),
    from_date: date = Form(...),
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    project = db.query(models.Project).filter_by(id=project_id).first()
    if not project:
        return RedirectResponse("/projects", status_code=302)

    emp = db.get(models.Employee, employee_id)
    if not emp:
        request.session["_flash_error"] = "Employee not found."
        return RedirectResponse(f"/projects/{project_id}", status_code=302)

    if project.team_id:
        member_ids = {e.id for e in _active_team_members(db, project.team_id)}
        if employee_id not in member_ids:
            request.session["_flash_error"] = "Co-pilot must be a current member of the project's team."
            return RedirectResponse(f"/projects/{project_id}", status_code=302)

    existing = (
        db.query(models.EmployeeProjectAssignment)
        .filter_by(
            project_id=project_id,
            employee_id=employee_id,
            role_type=models.ProjectRoleType.co_pilot,
            to_date=None,
        )
        .first()
    )
    if existing:
        request.session["_flash_error"] = f"{emp.name} is already a co-pilot on this project."
        return RedirectResponse(f"/projects/{project_id}", status_code=302)

    as_pilot = (
        db.query(models.EmployeeProjectAssignment)
        .filter_by(
            project_id=project_id,
            employee_id=employee_id,
            role_type=models.ProjectRoleType.pilot,
            to_date=None,
        )
        .first()
    )
    if as_pilot:
        request.session["_flash_error"] = f"{emp.name} is already the pilot of this project."
        return RedirectResponse(f"/projects/{project_id}", status_code=302)

    db.add(models.EmployeeProjectAssignment(
        employee_id=employee_id,
        project_id=project_id,
        role_on_project="Co-pilot",
        role_type=models.ProjectRoleType.co_pilot,
        from_date=from_date,
    ))
    db.commit()

    _notify_assignment(db, background_tasks, request, emp, project, "Co-pilot", from_date)
    return RedirectResponse(f"/projects/{project_id}", status_code=302)


@router.post("/{project_id}/end-copilot/{assignment_id}")
@router.post("/{project_id}/end-shadow/{assignment_id}")  # legacy alias
async def end_copilot(
    project_id: int,
    assignment_id: int,
    to_date: date = Form(...),
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    a = db.query(models.EmployeeProjectAssignment).filter_by(
        id=assignment_id,
        project_id=project_id,
        role_type=models.ProjectRoleType.co_pilot,
    ).first()
    _close_assignment(db, a, to_date)
    db.commit()
    return RedirectResponse(f"/projects/{project_id}", status_code=302)


@router.post("/{project_id}/transfer-copilot/{assignment_id}")
@router.post("/{project_id}/transfer-shadow/{assignment_id}")  # legacy alias
async def transfer_copilot(
    project_id: int,
    assignment_id: int,
    background_tasks: BackgroundTasks,
    request: Request,
    new_employee_id: int = Form(...),
    from_date: date = Form(...),
    user: str = Depends(require_login),
    db: Session = Depends(get_db),
):
    project = db.query(models.Project).filter_by(id=project_id).first()
    if not project:
        return RedirectResponse("/projects", status_code=302)

    old = db.query(models.EmployeeProjectAssignment).filter_by(
        id=assignment_id,
        project_id=project_id,
        role_type=models.ProjectRoleType.co_pilot,
    ).first()
    if not old or old.to_date:
        request.session["_flash_error"] = "That co-pilot assignment is no longer active."
        return RedirectResponse(f"/projects/{project_id}", status_code=302)

    emp = db.get(models.Employee, new_employee_id)
    if not emp:
        request.session["_flash_error"] = "Employee not found."
        return RedirectResponse(f"/projects/{project_id}", status_code=302)

    as_pilot = (
        db.query(models.EmployeeProjectAssignment)
        .filter_by(
            project_id=project_id,
            employee_id=new_employee_id,
            role_type=models.ProjectRoleType.pilot,
            to_date=None,
        )
        .first()
    )
    if as_pilot:
        request.session["_flash_error"] = f"{emp.name} is already the pilot of this project."
        return RedirectResponse(f"/projects/{project_id}", status_code=302)

    if project.team_id:
        member_ids = {e.id for e in _active_team_members(db, project.team_id)}
        if new_employee_id not in member_ids:
            request.session["_flash_error"] = "Co-pilot must be a current member of the project's team."
            return RedirectResponse(f"/projects/{project_id}", status_code=302)

    _close_assignment(db, old, from_date)
    db.add(models.EmployeeProjectAssignment(
        employee_id=new_employee_id,
        project_id=project_id,
        role_on_project="Co-pilot",
        role_type=models.ProjectRoleType.co_pilot,
        from_date=from_date,
    ))
    db.commit()

    _notify_assignment(db, background_tasks, request, emp, project, "Co-pilot", from_date)
    return RedirectResponse(f"/projects/{project_id}", status_code=302)
