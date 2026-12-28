"""
Backend Server-Side Pagination Service.
Provides consistent, validated pagination across all system listings:
- parse_pagination_params: Validates page and page_size on backend
- paginate_cursor: MongoDB count_documents + skip + limit pagination
- paginate_aggregation: MongoDB $facet pipeline pagination
- paginate_sequence: Pagination over post-processed lists when needed
"""

import math
from database import get_db

ALLOWED_PAGE_SIZES = (10, 20, 50, 100)
DEFAULT_PAGE_SIZE = 10
MAX_PAGE_SIZE = 100


def parse_pagination_params(args, default_page_size=DEFAULT_PAGE_SIZE, max_page_size=MAX_PAGE_SIZE, allowed_sizes=ALLOWED_PAGE_SIZES):
    """
    Safely parses and validates `page` and `page_size` from request args.
    Resets invalid or out-of-range inputs cleanly.
    """
    raw_page = args.get("page", "1")
    raw_size = args.get("page_size") or args.get("per_page") or default_page_size

    try:
        page = int(raw_page)
        if page < 1:
            page = 1
    except (ValueError, TypeError):
        page = 1

    try:
        page_size = int(raw_size)
    except (ValueError, TypeError):
        page_size = default_page_size

    if page_size < 1:
        page_size = default_page_size
    elif page_size > max_page_size:
        page_size = max_page_size

    if allowed_sizes and page_size not in allowed_sizes:
        # Snap to nearest allowed size or cap cleanly
        page_size = min(allowed_sizes, key=lambda x: abs(x - page_size))

    return page, page_size


def build_pagination_meta(total_count, page, page_size, allowed_sizes=ALLOWED_PAGE_SIZES):
    """Computes complete pagination metadata, clamping invalid page numbers cleanly."""
    total_count = max(0, int(total_count))
    total_pages = max(1, math.ceil(total_count / page_size)) if total_count > 0 else 1

    if page > total_pages:
        page = total_pages
    if page < 1:
        page = 1

    if total_count == 0:
        start_index = 0
        end_index = 0
    else:
        start_index = (page - 1) * page_size + 1
        end_index = min(page * page_size, total_count)

    # Windowed page numbers for clean UI links
    window_start = max(1, page - 2)
    window_end = min(total_pages, page + 2)
    page_numbers = list(range(window_start, window_end + 1))

    return {
        "page": page,
        "page_size": page_size,
        "total_count": total_count,
        "total_pages": total_pages,
        "has_prev": page > 1,
        "has_next": page < total_pages,
        "prev_page": page - 1 if page > 1 else 1,
        "next_page": page + 1 if page < total_pages else total_pages,
        "start_index": start_index,
        "end_index": end_index,
        "page_numbers": page_numbers,
        "allowed_sizes": list(allowed_sizes)
    }


def paginate_cursor(collection, query, sort_spec, page=1, page_size=DEFAULT_PAGE_SIZE, projection=None, allowed_sizes=ALLOWED_PAGE_SIZES):
    """
    Executes MongoDB server-side pagination using count_documents, sort, skip, and limit.
    Handles deleting the last item on a page by clamping page <= total_pages before skipping.
    Returns: (items: list, meta: dict)
    """
    total_count = collection.count_documents(query)
    meta = build_pagination_meta(total_count, page, page_size, allowed_sizes=allowed_sizes)
    actual_page = meta["page"]
    skip_val = (actual_page - 1) * page_size

    if total_count == 0:
        return [], meta

    cursor = collection.find(query, projection)
    if sort_spec:
        cursor = cursor.sort(sort_spec)
    items = list(cursor.skip(skip_val).limit(page_size))
    return items, meta


def paginate_aggregation(collection, pipeline_stages, page=1, page_size=DEFAULT_PAGE_SIZE, allowed_sizes=ALLOWED_PAGE_SIZES):
    """
    Executes MongoDB server-side pagination inside an aggregation pipeline using $facet.
    Automatically handles page clamping if requested page exceeds total pages.
    """
    count_pipeline = list(pipeline_stages) + [{"$count": "total"}]
    count_res = list(collection.aggregate(count_pipeline))
    total_count = count_res[0]["total"] if count_res else 0

    meta = build_pagination_meta(total_count, page, page_size, allowed_sizes=allowed_sizes)
    if total_count == 0:
        return [], meta

    actual_page = meta["page"]
    skip_val = (actual_page - 1) * page_size
    data_pipeline = list(pipeline_stages) + [{"$skip": skip_val}, {"$limit": page_size}]
    items = list(collection.aggregate(data_pipeline))
    return items, meta


def paginate_sequence(items, page=1, page_size=DEFAULT_PAGE_SIZE, allowed_sizes=ALLOWED_PAGE_SIZES):
    """Paginates an already-filtered sequence when database-level sorting isn't feasible."""
    total_count = len(items)
    meta = build_pagination_meta(total_count, page, page_size, allowed_sizes=allowed_sizes)
    if total_count == 0:
        return [], meta
    actual_page = meta["page"]
    start = (actual_page - 1) * page_size
    end = start + page_size
    return list(items[start:end]), meta
