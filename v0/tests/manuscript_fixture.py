def manuscript(edit, syllables=3, title="Study"):
    """Fixed one-route exercise used for separate-score and repeat tests."""
    from copy import deepcopy
    book = deepcopy(edit)
    assert not book.pop("decisions", [])
    routes = book.pop("routes")
    route, = routes.values()
    route["textKinds"] = [dict(syllables=syllables, vocalise=True)]
    for row in book.get("order", []):
        for key in ("first", "last"):
            row[key] = str(row[key])
    return dict(format="thaulian.authoring/v0.4", song=dict(title=title, languages=[]),
                singing=dict(score=book, routes=routes))
