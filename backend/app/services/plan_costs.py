"""Keep billable rows aligned with actual itinerary stops."""
from ..models.schemas import Meal


def reconcile_costs(plan):
    active = {item.name for day in plan.days for item in [*day.attractions, *day.meals] if not isinstance(item, Meal) or not item.placeholder}
    if plan.priced_selection is not None:
        catalog = {row.name: row for row in plan.price_catalog}
        for row in plan.priced_selection:
            previous = catalog.get(row.name)
            if row.price is not None or previous is None:
                catalog[row.name] = row
        plan.price_catalog = list(catalog.values())
        rows = {name: row for name, row in catalog.items() if name in active}
        from ..models.schemas import PricedSelection
        people = plan.traveler_count or next((row.people for row in rows.values()), 1)
        for name in sorted(active):
            rows.setdefault(name, PricedSelection(name=name, people=people))
        plan.priced_selection = list(rows.values())
    return plan
