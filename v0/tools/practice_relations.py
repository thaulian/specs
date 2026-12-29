"""Assignment trees and track references after structural validation."""


def phrase_banks(route, path):
    yield route["phrases"], path + "/phrases"
    for i, choice in enumerate(route.get("choices", [])):
        for j, option in enumerate(choice["options"]):
            yield option["phrases"], f"{path}/choices/{i}/options/{j}/phrases"


def check_assignments(routes, require):
    if not any("assignment" in route for route in routes):
        return
    names, titles, duties, pairs = {}, {}, {}, {}
    for i, route in enumerate(routes):
        path = f"/routes/{i}"
        where = path + "/assignment"
        require("assignment" in route, "P13a", where, "missing assignment")
        for rows, bank in phrase_banks(route, path):
            for j, row in enumerate(rows):
                require("performer" in row, "P13b", f"{bank}/{j}/performer", "missing performer")
        assignment = route["assignment"]
        base = ()
        for j, part in enumerate(assignment["base"]):
            base += (part["id"],)
            require(names.setdefault(base, part["label"]) == part["label"],
                    "P13c", f"{where}/base/{j}/label", "inconsistent part name")
        title = assignment.get("dutyLabel")
        require(titles.setdefault(base, title) == title, "P13d", where + "/dutyLabel",
                "inconsistent duty title")
        duty = assignment["duty"]
        role = None
        if duty is not None:
            role = duty["id"]
            require(duties.setdefault(role, duty["label"]) == duty["label"],
                    "P13e", where + "/duty/label", "inconsistent duty name")
        require((base, role) not in pairs, "P13f", where, "duplicate base and duty")
        pairs[base, role] = where

    for (base, _), where in pairs.items():
        require((base, None) in pairs, "P13g", where + "/base", "missing route without duty")
        require(not any(base[:n] in titles for n in range(1, len(base))), "P13h",
                where + "/base", "only leaf paths may be selected")


def check_channels(track, path, choices, require):
    for route, backup in track.get("fallback", {}).items():
        require(backup.get("slow", {}).keys() == track.get("slow", {}).keys(),
                "P14c", f"{path}/fallback/{route}/slow", "backup rates must match main track")
    for key, mapping in track.get("choiceChannels", {}).items():
        where = f"{path}/choiceChannels/{key}"
        require(key in choices, "P14d", where, "unknown choice")
        owner, options = choices[key]
        require(mapping.keys() == options.keys(), "P14e", where, "expected exactly the declared options")
        used = set()
        for option, indices in mapping.items():
            require(indices or not options[option], "P14f", f"{where}/{option}",
                    "a sung option needs a channel")
            for j, index in enumerate(indices):
                here = f"{where}/{option}/{j}"
                require(index < len(track["channels"]), "P14g", here, "channel index out of range")
                require(index not in used, "P14h", here, "channel reused in the same choice")
                require(track["channels"][int(index)] == [owner], "P14i", here,
                        "expected a channel dedicated to the choice's route")
                used.add(index)


def check_relations(view, tracks, require):
    """Check route assignments even if a standalone practice fragment has no tracks."""
    routes = view["routes"]
    check_assignments(routes, require)
    labels = {row["label"] for row in routes}
    groups = set()
    for label, members in view.get("abbreviations", {}).items():
        path = f"/abbreviations/{label}"
        require(label not in labels, "P13i", path, "conflict with a route label")
        group = frozenset(members)
        require(group not in groups, "P13j", path, "same group under two names")
        groups.add(group)

    choices = {}
    for i, route in enumerate(routes):
        for j, choice in enumerate(route.get("choices", [])):
            key = choice["id"]
            require(key not in choices, "P14a", f"/routes/{i}/choices/{j}/id",
                    "choice id must be unique across routes")
            choices[key] = route["id"], {opt["id"]: bool(opt["phrases"]) for opt in choice["options"]}

    all_routes = {row["id"] for row in routes}
    instruments = set()
    for i, part in enumerate(view["accompaniment"]):
        require(part["id"] not in instruments and part["id"] not in all_routes,
                "P14j", f"/accompaniment/{i}/id", "duplicate instrument or route id")
        instruments.add(part["id"])
    require(not view["interludes"] or instruments or view.get("instruments"),
            "P14l", "/interludes", "instrumental passage without declared instruments")
    if tracks is None:
        return
    versions, tones = {}, set()
    for i, track in enumerate(tracks):
        path = f"/tracks/{i}"
        check_channels(track, path, choices, require)
        if track["id"] in instruments:
            require("sound" not in track, "P14n", path + "/sound", "instrument track cannot be a tone track")
            continue
        if "channels" in track:
            audience = {r for lane in track["channels"] if lane for r in lane}
        elif "part" in track:
            audience = {track["part"]}
        else:
            audience = all_routes
        if "sound" in track:
            for route in sorted(audience):
                require(route not in tones, "P14m", path + "/sound",
                        f"more than one tone track for route {route}")
                tones.add(route)
            continue
        singer = track.get("singer", track["id"])
        style = track.get("singerStyle")
        for route in audience:
            seen = versions.setdefault((singer, route), set())
            require(not seen or (style is not None and None not in seen and style not in seen),
                    "P14b", path + "/singerStyle", f"ambiguous singer version for route {route}")
            seen.add(style)

    embedded = len(view["accompaniment"]) == 1 and all([] in t.get("channels", []) for t in tracks)
    if not embedded:
        track_ids = {t["id"] for t in tracks}
        for i, part in enumerate(view["accompaniment"]):
            require(part["id"] in track_ids, "P14k", f"/accompaniment/{i}/id",
                    "missing instrument track or shared instrument channel")
