"""Write the field tables of a document from its JSON Schema, or check that they still agree.

A table goes between <!-- fields: file.schema.json --> and <!-- /fields -->.
"""
from argparse import ArgumentParser
import json
from pathlib import Path
import re

BLOCK = re.compile(r"(<!-- fields: (\S+) -->\n).*?(<!-- /fields -->)", re.S)
KINDS = dict(string="字串", integer="整數", number="數", boolean="布林", null="null", object="物件", array="陣列")


def join(base, more):
    merged = {**base, **more}
    for key, empty in (("required", []), ("properties", {})):
        if key in base or key in more:
            old, new = base.get(key, empty), more.get(key, empty)
            merged[key] = [*old, *new] if key == "required" else {**old, **new}
    return merged


def load(path):
    """Read a schema with every neighbouring file it refers to folded into its own definitions."""
    root = json.loads(path.read_text(encoding="utf-8"))
    others = {}

    def fold(node, home):
        if isinstance(node, list):
            return [fold(item, home) for item in node]
        if not isinstance(node, dict):
            return node
        node = {key: fold(value, home) for key, value in node.items()}
        name, _, pointer = node.get("$ref", "").partition("#")
        if "$ref" in node and (name or home):
            name = name or home
            if name not in others:
                others[name] = json.loads((path.parent / name).read_text(encoding="utf-8"))
            key = name + "#" + pointer
            if key not in root["$defs"]:
                root["$defs"][key] = None   # reserves the name against a circle
                target = others[name]
                for step in pointer.strip("/").split("/"):
                    target = target[step]
                root["$defs"][key] = fold(target, name)
            node["$ref"] = "#/$defs/" + key
        return node

    root.setdefault("$defs", {})
    for key, value in list(root.items()):
        if key != "$defs":
            root[key] = fold(value, "")
    for key, value in list(root["$defs"].items()):
        if "#" not in key:
            root["$defs"][key] = fold(value, "")
    return root


class Schema:
    def __init__(self, path):
        self.root = load(path)
        self.missing = []

    def follow(self, node):
        """Merge a reference with what stands beside it, which takes precedence."""
        while "$ref" in node:
            pointer = node["$ref"]
            if not pointer.startswith("#/$defs/"):
                raise ValueError(f"Unsupported reference {pointer}")
            target = self.root["$defs"][pointer.removeprefix("#/$defs/")]
            beside = {k: v for k, v in node.items() if k != "$ref"}
            node = join(target, beside)
        return node

    def kind(self, node, found):
        node = self.follow(node)
        if "title" in node and not node.get("properties"):
            return node["title"]   # a value with a name of its own, explained once in the document
        if "const" in node:
            return f"`{json.dumps(node['const'], ensure_ascii=False)}`"
        if "enum" in node:
            return "、".join(f"`{json.dumps(v, ensure_ascii=False)}`" for v in node["enum"])
        for key in ("anyOf", "oneOf"):
            if key in node and "type" not in node:
                return " 或 ".join(self.kind(part, found) for part in node[key])
        if node.get("properties"):
            forms = [part for part in node.get("oneOf", []) if "properties" in part]
            base = {k: v for k, v in node.items() if k not in ("oneOf", "title")}
            names = []
            for form in [join(base, part) for part in forms] or [node]:
                if "title" not in form:
                    raise ValueError(f"Name this object with a title: {list(form['properties'])}")
                found.append((form["title"], form))
                names.append(f"[{form['title']}](#{form['title'].lower()})")
            return " 或 ".join(names)
        kinds = node.get("type", [])
        kinds = [kinds] if isinstance(kinds, str) else kinds
        if kinds == ["array"]:
            if "prefixItems" in node:
                return "[" + ", ".join(self.kind(item, found) for item in node["prefixItems"]) + "]"
            least = f"（至少 {node['minItems']} 項）" if node.get("minItems") else ""
            if "items" not in node:
                return "空陣列" if node.get("maxItems") == 0 else "陣列" + least
            item = self.kind(node["items"], found)
            return ("（" + item + "）" if " 或 " in item or "、" in item else item) + " 陣列" + least
        if kinds == ["object"] and isinstance(node.get("additionalProperties"), dict):
            key = self.follow(node.get("propertyNames", {})).get("title", "名稱")
            return f"{key} → " + self.kind(node["additionalProperties"], found)
        return " 或 ".join(KINDS[k] for k in kinds) or "任意"

    def tables(self):
        top = self.root.get("title", "Top")
        queue, done, out = [(top, self.root)], {}, []
        while queue:
            title, node = queue.pop(0)
            if title in done:
                if done[title] != node["properties"]:
                    raise ValueError(f"Two different objects are called {title}")
                continue
            done[title] = node["properties"]
            out += [f"### {title}", "", "| 欄位 | 型別 | 必填 | 說明 |", "| --- | --- | --- | --- |"]
            for field, value in node["properties"].items():
                found = []
                kind = self.kind(value, found)
                queue += found
                text = self.follow(value).get("description", "")
                if not text:
                    self.missing.append(f"{title}.{field}")
                required = "是" if field in node.get("required", []) else "否"
                out.append(f"| `{field}` | {kind} | {required} | {text} |")
            out.append("")
        return "\n".join(out)


def rendered(document):
    text = document.read_text(encoding="utf-8")
    return text, BLOCK.sub(lambda m: m[1] + Schema(document.parent / m[2]).tables() + m[3], text)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("write", "check", "missing"))
    parser.add_argument("files", nargs="+", type=Path, help="documents, or schemas for missing")
    args = parser.parse_args()
    wrong = False
    for path in args.files:
        if args.mode == "missing":
            schema = Schema(path)
            schema.tables()
            print(*schema.missing, sep="\n")
            wrong |= bool(schema.missing)
            continue
        old, new = rendered(path)
        if args.mode == "write":
            path.write_text(new, encoding="utf-8")
        elif old != new:
            print(f"{path}: field tables differ from the schema")
            wrong = True
    parser.exit(int(wrong))
