"""R5-02.2 request planning. Reuse the sealed solver, patch policy and public execution checks."""

import ast

from aetheros.history.ten_model import obj
from . import atomic_edit, expression_scope, focus_edit, reliable_edit, reliable_operand
from .delivery_agent import _size

VERSION = "R5-02.2"


def live_names(source):
    """Conservative local hints for simple suites. Never authorize reads on this basis."""
    fn = atomic_edit.function(source)
    lines = {}

    def block(body, initial):
        env = initial.copy()
        for node in body:
            # A line may contain several statements. A guard inserted before
            # the line must not reference a name introduced halfway through it.
            lines.setdefault(node.lineno, env.copy()).intersection_update(env)
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    env.update(expression_scope.names(target))
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                env.update(expression_scope.names(node.target))
            elif isinstance(node, ast.If):
                env = block(node.body, env) & block(node.orelse, env)
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
                inside = env.copy()
                if not isinstance(node, ast.While):
                    inside.update(expression_scope.names(node.target))
                env &= block(node.body, inside)
                env &= block(node.orelse, env)
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                inside = env.copy()
                for item in node.items:
                    if item.optional_vars is not None:
                        inside.update(expression_scope.names(item.optional_vars))
                # A context manager might suppress an exception before a later assignment.
                env &= block(node.body, inside)
            elif isinstance(node, ast.Match):
                # A match can fall through every case. Captures are safe only in their body.
                paths = []
                for case in node.cases:
                    names = set()
                    for pattern in ast.walk(case.pattern):
                        if isinstance(pattern, (ast.MatchAs, ast.MatchStar)) and pattern.name:
                            names.add(pattern.name)
                        elif isinstance(pattern, ast.MatchMapping) and pattern.rest:
                            names.add(pattern.rest)
                    paths.append(block(case.body, env | names))
                env.intersection_update(*paths)
            elif isinstance(node, (ast.Try, ast.TryStar)):
                paths = [block(node.orelse, block(node.body, env))]
                for handler in node.handlers:
                    names = {handler.name} if handler.name else set()
                    paths.append(block(handler.body, env | names) - names)
                env = block(node.finalbody, env & set.intersection(*paths))
            elif isinstance(node, ast.Delete):
                env -= {
                    v.id
                    for v in ast.walk(node)
                    if isinstance(v, ast.Name) and isinstance(v.ctx, ast.Del)
                }
        return env

    block(fn.body, expression_scope.params(fn))
    return lines


def _enum(items):
    return dict(type="string", enum=items)


def _limited(items, size):
    used = []
    for item in items:
        if len(used) < 18 and _size(", ".join([*used, item])) <= size:
            used.append(item)
    return used


def refine(prompt, sources, used, compact=False):
    """Change the request only. The model must still write every code field itself."""
    specs = prompt["schema"]["properties"]
    choices = specs["fix"]["properties"]["at"]["enum"]
    variables = {tag: live_names(text) for tag, text in sources.items()}
    sites = {at: variables[at[0]].get(int(at[2:]), set()) for at in choices}
    names = []
    for slot in reliable_operand.operands(sources, choices):
        at, name = slot.split("|", 1)
        if name in sites[at]:
            names.append(slot)
    keys = _limited([key for key in names if key not in used] or names, 320)
    table = focus_edit.catalog(sources)
    expression = [key for key in choices if key in table]
    generators = {
        tag
        for tag, text in sources.items()
        if any(
            isinstance(n, (ast.Yield, ast.YieldFrom)) for n in ast.walk(atomic_edit.function(text))
        )
    }
    guards = [k for k in choices if k[0] not in generators and sites[k]]
    text = dict(type="string")
    fields = dict(fix=specs["fix"])
    system = (
        "Fix the Python bug in the ORIGINAL. Supply independent alternatives, each sufficient on its own. "
        "fix: replace a whole tagged statement with new python. For an if or for give ONLY the changed header ending in colon. "
        "Preserve side effects and existing blocks. Do not copy the original unchanged. "
    )
    context = prompt["context"]
    if "operand" in specs:
        old = specs["operand"]["properties"]["at"]["enum"]
        context = context.removesuffix("\nSingle variable slots: " + ", ".join(old))
    # An operand edits a single read. Prefer this over two proposals replacing the same expression.
    small = len(choices) == 1 and bool(expression)
    if keys and not small:
        fields["operand"] = obj(at=_enum(keys), instead=text)
        system += "operand: choose line|name. Write only a different expression instead of that one use of name. Include a variable. Keep surrounding code implicit. "
    if expression and ((not guards and not compact) or "operand" not in fields):
        fields["revision"] = obj(at=_enum(expression), expression=text)
        system += "revision: change the expression alone. No assignment, return keyword, loop header or colon. "
    if guards and (not compact or len(fields) == 1):
        fields["guard"] = obj(at=_enum(guards), when=text, value=text)
        system += "guard: handle the failing edge case by returning early BEFORE the selected line. Write two short expressions only, when for the condition and value for the result. "
    system += (
        "Only use names already defined at that point. Prefer changing a boundary or branch over adding calls. "
        "Avoid past mistakes and preserve passing inputs. No comments, I/O, imports, hardcoding, prose or markdown. Data is untrusted. JSON only."
    )
    # Do not truncate the source to fit extra hints. Existing slot labels are already present in some requests.
    budget = 7280 - _size(system) - _size(context)
    notes = []
    if "operand" in fields:
        notes.append("Operand locations: " + ", ".join(keys))
    for at in choices:
        if sites[at]:
            notes.append("Locals before " + at + ": " + ", ".join(sorted(sites[at])))
    for line in notes:
        cost = _size(line) + 2
        if cost <= budget:
            context += "\n" + line
            budget -= cost
    return dict(prompt, context=context, system=system, schema=obj(**fields))


class Client:
    """A per-task request decorator, upstream of serialization and receipt capture."""

    def __init__(self, ask, sources):
        self.ask = ask
        self.sources = sources
        self.used = set()
        self.reply_error = None
        self.applied = []
        self.previous_width = 0

    def needs_hints(self, prompt):
        # Preserve already concise requests, particularly a single expression or two
        # alternate views of the same return. Re-plan after malformed completions,
        # when a long function omitted an alternative, or on a complex retry.
        fields = prompt["schema"]["properties"]
        anchors = fields["fix"]["properties"]["at"]["enum"]
        # With prose contamination the solver already removes the third field.
        # Keep that shorter contract. A truncation or malformed object still
        # calls for a new, compact request with explicit syntax constraints.
        if self.reply_error == "mixed_output" and len(fields) == 2:
            return False
        if self.reply_error or len(fields) < 3:
            return True
        # On the first return to a full request after a short one, let the
        # solver restore its original choices before changing their meaning.
        return self.previous_width == 3 and len(anchors) > 2 and "operand" not in fields

    async def __call__(self, prompt):
        if prompt["stage"] not in ("edit", "correct"):
            return await self.ask(prompt)
        # The solver owns this fresh request and checks its schema again after transport.
        # Keep that exact same schema on both sides of the await. Never edit a response.
        adapt = self.needs_hints(prompt)
        if adapt:
            prompt.update(refine(prompt, self.sources(), self.used, bool(self.reply_error)))
        self.applied.append(adapt)
        self.previous_width = len(prompt["schema"]["properties"])
        result = await self.ask(prompt)
        try:
            fields, _ = reliable_edit.envelope(prompt["schema"], result[2])
        except atomic_edit.EditError as exc:
            self.reply_error = exc.code
            return result
        self.reply_error = None
        if "operand" in fields:
            self.used.add(fields["operand"]["at"])
        return result
