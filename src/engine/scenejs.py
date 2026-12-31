"""Static JavaScript analysis. Never import or evaluate code from a scene."""
from collections import defaultdict
import json
import math
import re

from tree_sitter import Language, Parser
import tree_sitter_javascript

LANGUAGE = Language(tree_sitter_javascript.language())
FUNCTIONS = {"function_declaration", "function_expression", "arrow_function", "method_definition"}
SCOPES = FUNCTIONS | {"statement_block", "program", "for_statement", "for_in_statement"}


def field(node, key):
    return node.child_by_field_name(key) if node else None


def children(node):
    return [c for c in node.named_children if c.type != "comment"] if node else []


def unwrap(node):
    while node and node.type == "parenthesized_expression":
        node = next(iter(children(node)), None)
    return node


def text(node):
    return node.text.decode("utf-8") if node else ""


def ancestor(node, kinds):
    node = node.parent
    while node and node.type not in kinds:
        node = node.parent
    return node


def inside(node, outer):
    return bool(node and outer and outer.start_byte <= node.start_byte and node.end_byte <= outer.end_byte)


def member(node):
    """A static chain, including quoted property access but not dynamic indexes."""
    parts = []
    node = unwrap(node)
    while node and len(parts) < 24:
        if node.type in ("identifier", "this", "shorthand_property_identifier"):
            return ".".join([text(node), *reversed(parts)])
        if node.type == "member_expression":
            parts.append(text(field(node, "property")))
        elif node.type == "subscript_expression" and field(node, "index").type == "string":
            key = text(field(node, "index"))[1:-1]
            if not re.fullmatch(r"[\w$]+", key):
                break
            parts.append(key)
        else:
            break
        node = unwrap(field(node, "object"))
    return ""


def args(node):
    return children(field(node, "arguments"))


def callee(node):
    return member(field(node, "function") or field(node, "constructor"))


def walk(root):
    stack = [root]
    while stack:
        n = stack.pop()
        yield n
        # Large literal data belongs to the JSON reader, not to control flow.
        if n.type in ("object", "array") and n.end_byte-n.start_byte > 8192:
            try:
                json.loads(n.text)
                continue
            except (ValueError, RecursionError):
                pass
        stack.extend(reversed(n.named_children))


def operator(n):
    return text(field(n, "operator"))


def loop_source(node, item):
    """Accept an element loop or a local bound to an indexed element."""
    loop = ancestor(node, {"for_in_statement", "for_statement"})
    if not loop:
        return None, ""
    if loop.type == "for_in_statement":
        if text(field(loop, "left")) == item and operator(loop) == "of":
            return loop, member(field(loop, "right"))
    else:
        initial = children(field(loop, "initializer"))
        if len(initial) != 1 or initial[0].type != "variable_declarator":
            return None, ""
        counter = member(field(initial[0], "name"))
        if not counter or text(unwrap(field(initial[0], "value"))) != "0":
            return None, ""
        body = field(loop, "body")
        for statement in children(body):
            if statement.start_byte >= node.start_byte:
                break
            if statement.type not in ("lexical_declaration", "variable_declaration"):
                continue
            for decl in children(statement):
                value = field(decl, "value")
                if (member(field(decl, "name")) != item or not value or
                        value.type != "subscript_expression"):
                    continue
                seq = member(field(value, "object"))
                idx = member(field(value, "index"))
                cond = unwrap(field(loop, "condition"))
                update = field(loop, "increment")
                if (idx == counter and member(field(cond, "left")) == idx and operator(cond) == "<"
                        and member(field(cond, "right")) == seq+".length"
                        and operator(update) == "++" and member(field(update, "argument")) == idx):
                    return loop, seq
    return None, ""


class Program:
    def __init__(self, source):
        self.raw = source.encode("utf-8")
        self.tree = Parser(LANGUAGE).parse(self.raw)
        self.root = self.tree.root_node
        if self.root.has_error or self.root.descendant_count > 2000000:
            raise ValueError("unsupported script syntax or size")
        self.nodes = defaultdict(list)
        self.defs = defaultdict(list)
        self.writes = defaultdict(list)
        writes = []
        for i, n in enumerate(walk(self.root)):
            if i > 180000:
                raise ValueError("script analysis budget")
            if n.type in ("string_fragment", "comment", "number", "property_identifier", "identifier"):
                continue
            self.nodes[n.type].append(n)
            if n.type == "variable_declarator":
                key = member(field(n, "name"))
                scope = ancestor(n, FUNCTIONS | {"program"} if n.parent.type == "variable_declaration" else SCOPES)
                self.defs[scope, key].append(field(n, "value"))
            elif n.type in FUNCTIONS:
                if n.type == "function_declaration":
                    self.defs[ancestor(n, SCOPES), member(field(n, "name"))].append(None)
                for param in children(field(n, "parameters")) or [field(n, "parameter")]:
                    if param:
                        self.defs[n, member(param)].append(None)
            elif n.type in ("assignment_expression", "augmented_assignment_expression", "update_expression"):
                dest = field(n, "left") or field(n, "argument")
                key = member(dest)
                if key:
                    writes.append((dest, key, field(n, "right") if n.type == "assignment_expression" else None))
        for dest, key, value in writes:
            self.writes[self.scope(dest, key), key].append(value)

    def scope(self, node, key):
        base = key.split(".", 1)[0]
        scope = ancestor(node, SCOPES)
        while scope and (scope, base) not in self.defs:
            scope = ancestor(scope, SCOPES)
        return scope or self.root

    def definition(self, node):
        name = member(node)
        scope = self.scope(node, name)
        if not name or self.writes.get((scope, name)):
            return None
        defs = self.defs.get((scope, name))
        if defs and len(defs) == 1 and defs[0] and defs[0].end_byte <= node.start_byte:
            return unwrap(defs[0])
        return None

    def resolve(self, node):
        node = unwrap(node)
        for _ in range(12):
            if not node or node.type != "identifier":
                break
            value = self.definition(node)
            if not value:
                break
            node = value
        return node

    def name(self, node, depth=0):
        """Follow immutable aliases of simple objects within their lexical scopes."""
        node = self.resolve(node)
        if node and depth < 12 and node.type == "member_expression":
            base = self.name(field(node, "object"), depth+1)
            if base:
                return base+"."+text(field(node, "property"))
        return member(node)

    def literal(self, node):
        node = self.resolve(node)
        if node and node.type == "string":
            raw = text(node)
            if raw.startswith('"'):
                try:
                    return json.loads(raw)
                except ValueError:
                    return None
            if "\\" not in raw:
                return raw[1:-1]
        return None

    def calls(self, suffix):
        return [n for n in self.nodes["call_expression"]
                if text(field(field(n, "function"), "property")) == suffix]

    def apply(self, edits):
        # Tree-sitter positions are UTF-8 byte offsets, including for non-ASCII scripts.
        data = self.raw
        for pos, insertion in sorted(edits, reverse=True):
            data = data[:pos]+insertion.encode("utf-8")+data[pos:]
        if len(data) > 8000000 or Parser(LANGUAGE).parse(data).root_node.has_error:
            return None
        return data.decode("utf-8")

    def affine(self, node, leaf, depth=0):
        """Return (input, gain, bias) for one-variable arithmetic, or unknown."""
        if depth > 16:
            return None
        n = self.resolve(node)
        if not n:
            return None
        if n.type == "number":
            try:
                value = float(text(n))
                return (None, 0., value) if math.isfinite(value) else None
            except ValueError:
                return None
        op = operator(n)
        if n.type == "unary_expression" and op in ("+", "-"):
            term = self.affine(field(n, "argument"), leaf, depth+1)
            if term and op == "-":
                return term[0], -term[1], -term[2]
            return term
        if n.type != "binary_expression" or op not in ("+", "-", "*", "/"):
            return leaf(n)
        a = self.affine(field(n, "left"), leaf, depth+1)
        b = self.affine(field(n, "right"), leaf, depth+1)
        if not a or not b:
            return None
        if op in ("+", "-"):
            if a[0] and b[0] and a[0] != b[0]:
                return None
            sign = 1 if op == "+" else -1
            return a[0] or b[0], a[1]+sign*b[1], a[2]+sign*b[2]
        if op == "*" and not a[0]:
            a, b = b, a
        if b[0] or (op == "/" and b[2] == 0):
            return None
        if op == "/":
            return a[0], a[1]/b[2], a[2]/b[2]
        return a[0], a[1]*b[2], a[2]*b[2]

    def buffer_transform(self):
        def point(n):
            if n.type != "subscript_expression":
                return None
            idx = unwrap(field(n, "index"))
            if idx.type == "identifier":
                index = (text(idx), 1, 0)
            elif operator(idx) == "+":
                a, b = unwrap(field(idx, "left")), unwrap(field(idx, "right"))
                if a.type == "number":
                    a, b = b, a
                if a.type != "identifier" or text(b) != "1":
                    return None
                index = (text(a), 1, 1)
            else:
                return None
            base = member(field(n, "object"))
            if index and base:
                return ((base, *index), 1., 0.)

        draws = {ancestor(n, FUNCTIONS) for n in self.calls("createModelData")}
        candidates = defaultdict(set)
        previous = None
        for store in self.nodes["assignment_expression"]:
            left = field(store, "left")
            if left.type != "subscript_expression":
                previous = None
                continue
            dest = member(field(left, "object"))
            term = self.affine(field(store, "right"), point)
            if not dest or not term or not term[0] or not term[1]:
                previous = None
                continue
            key, gain, bias = term
            scope = ancestor(store, SCOPES)
            if previous:
                last, target, ref, unit, offset = previous
                if (last == scope and target == dest and key[:-1] == ref[:-1] and
                        key[-1] == ref[-1]+1 and math.isclose(gain, unit) and unit > 0):
                    candidates[ancestor(store, FUNCTIONS) in draws].add((-offset/unit, -bias/gain, unit))
            previous = scope, dest, key, gain, bias
        matches = candidates[True] or candidates[False]
        if len(matches) == 1:
            x, y, unit = next(iter(matches))
            return [x or 0., y or 0.], unit
        if matches:
            raise ValueError("ambiguous vertex coordinates")
        return [0., 0.], 1.

    def placement(self, origin, props):
        pivot, unit = self.buffer_transform()
        scale = 1.

        def scalar(n):
            path = self.name(n)
            if path.startswith("scriptProperties."):
                value = props.get(path.split(".", 1)[1])
                if isinstance(value, dict):
                    value = value.get("value")
                if type(value) in (int, float, str):
                    return None, 0., float(value)
                return None
            if path.endswith((".origin.x", ".origin.y")):
                position = self.reference(field(n, "object"))
                if position and member(self.reference(field(position, "object"))) == "thisLayer":
                    return path[-1], 1., 0.
                return None
            # An external runtime translation has no static contribution.
            if n.type == "member_expression" and path:
                return "runtime", 1., 0.

        def static_part(n, op):
            n = self.resolve(n)
            term = self.affine(n, scalar)
            if term and term[0] != "runtime":
                return term
            if n and operator(n) in op:
                a, b = field(n, "left"), field(n, "right")
                if self.name(self.resolve(b)) and self.resolve(b).type == "member_expression":
                    return self.affine(a, scalar)

        targets = self.layer_targets()
        for store in self.nodes["assignment_expression"]:
            dest = member(field(store, "left"))
            if (not dest.endswith((".origin", ".scale")) or
                    self.identity(store, dest.rsplit(".", 1)[0]) not in targets):
                continue
            value = self.resolve(field(store, "right"))
            if callee(value) != "Vec3" or len(args(value)) < 2:
                continue
            x, y = args(value)[:2]
            if dest.endswith(".origin"):
                for i, part in enumerate((x, y)):
                    term = static_part(part, {"+", "-"})
                    if term and term[:2] == ("xy"[i], 1.):
                        origin[i] += term[2]
            else:
                a, b = static_part(x, {"*"}), static_part(y, {"*"})
                if a and a == b and a[0] is None:
                    scale = a[2]
        return origin, pivot, unit, scale

    def reference(self, node, depth=0):
        """Trace a single assignment or immutable object field back to its value."""
        if depth > 12 or not node:
            return None
        node = unwrap(node)
        key = member(node)
        if not key or key == "thisLayer":
            return node
        scope = self.scope(node, key)
        values = [v for v in self.defs.get((scope, key), ()) if v]
        values.extend(self.writes.get((scope, key), ()))
        if values:
            if len(values) != 1 or not values[0]:
                return None
            return self.reference(values[0], depth+1)
        if node.type == "member_expression":
            obj = self.reference(field(node, "object"), depth+1)
            if obj and obj.type == "object":
                items = [field(c, "value") for c in children(obj) if c.type == "pair"
                         and text(field(c, "key")).strip("'\"") == text(field(node, "property"))]
                if len(items) == 1:
                    return self.reference(items[0], depth+1)
        return node

    def visibility(self):
        for store in self.nodes["assignment_expression"]:
            dest = member(field(store, "left"))
            if not dest.endswith(".visible"):
                continue
            value = self.resolve(field(store, "right"))
            if operator(value) in ("!==", "!=", "==", "==="):
                a, b = field(value, "left"), field(value, "right")
                if text(b) != ("false" if "!" in operator(value) else "true"):
                    continue
                value = self.resolve(a)
            if not member(value).endswith(".visible"):
                continue
            owner = self.reference(field(value, "object"))
            yield store, dest[:-8], member(owner) == "thisLayer"

    def identity(self, node, path):
        item, _, suffix = path.partition(".")
        loop, seq = loop_source(node, item)
        if seq:
            return self.scope(loop, seq), seq, suffix
        return self.scope(node, path), path

    def layer_targets(self):
        targets = set()
        for call in self.calls("createLayer"):
            if (callee(call) != "thisScene.createLayer" or not args(call) or
                    not any(text(field(f, "key")).strip("'\"") == "model" for f in children(args(call)[0]))):
                continue
            node = call.parent
            if node.type == "arguments":
                node = node.parent.parent
            target = member(field(node, "left") or field(node, "name"))
            if target:
                targets.add(self.identity(call, target))
        return targets

    def controller_visible(self):
        targets = self.layer_targets()
        return any(linked and self.identity(store, target) in targets for store, target, linked in self.visibility())

    def primary_track(self, animations):
        calls = [args(n) for n in self.calls("setAnimation") if len(args(n)) >= 2
                 and text(self.resolve(args(n)[0])) == "0"]
        if len(calls) == 1:
            params = calls[0]
            value = self.resolve(params[1])
            single = True
            if value.type == "subscript_expression":
                seq = self.resolve(field(value, "object"))
                if seq.type == "array":
                    items = children(seq)
                    single = len(items) == 1
                    index = text(self.resolve(field(value, "index")))
                    i = int(index) if index.isdecimal() and len(index) < 8 else 0
                    value = items[i] if i < len(items) else None
            name = self.literal(value)
            if name in animations:
                return name, single and len(params) >= 3 and text(self.resolve(params[2])) == "true"
        return (next(iter(animations)) if len(animations) == 1 else None), False
