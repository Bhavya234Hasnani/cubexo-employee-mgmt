"""Shared list sorting for catalog / entity list pages."""


def apply_sort(query, model, sort: str):
    """Order by name A–Z (default), name Z–A, or recently updated."""
    if sort == "name_desc":
        return query.order_by(model.name.desc())
    if sort == "updated_desc":
        return query.order_by(model.updated_at.desc())
    return query.order_by(model.name.asc())
