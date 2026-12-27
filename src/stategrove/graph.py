"""Define a graph: nodes are functions, edges say what runs next."""

from __future__ import annotations

import contextvars
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

END = "end"
_answers: contextvars.ContextVar[list] = contextvars.ContextVar("answers")


class GraphError(ValueError):
    """The graph, or the way it is used, is wrong."""


class Pause(BaseException):  # not an Exception, so a node's own "except Exception" cannot swallow it
    def __init__(self, question):
        self.question = question


def pause(question):
    """Stop the run and wait for a person. Returns their answer when the run is resumed."""
    waiting = _answers.get()
    if waiting:
        return waiting.pop(0)
    raise Pause(question)


def append(old: list | None, new: list) -> list:
    """Reducer that adds to a list instead of replacing it."""
    return [*(old or []), *new]


@dataclass
class Node:
    run: Callable
    then: str | list[str] | Callable
    to: list[str]
    after_all: list[str] = field(default_factory=list)


class Graph:
    def __init__(self, start: str, reducers: dict[str, Callable] | None = None):
        self.start, self.reducers, self.nodes = start, reducers or {}, {}

    def node(self, then: str | list[str] | Callable = END, to: Iterable[str] = (), after_all: Iterable[str] = ()):
        """Add a function as a node.

        then       what runs next: a name, a list of names to run together, or a function that picks from ``to``
        after_all  wait until every node named here has finished
        """
        def add(fn: Callable) -> Callable:
            if fn.__name__ in self.nodes:
                raise GraphError(f"there are two nodes named {fn.__name__}")
            if callable(then) and not to:
                raise GraphError(f"{fn.__name__}: list the possible next nodes in to=[...]")
            targets = list(to) if callable(then) else [then] if isinstance(then, str) else list(then)
            self.nodes[fn.__name__] = Node(fn, then, targets, list(after_all))
            return fn
        return add

    def check(self) -> None:
        """Find mistakes before anything runs."""
        for name in [self.start, *(t for n in self.nodes.values() for t in [*n.to, *n.after_all])]:
            if name != END and name not in self.nodes:
                raise GraphError(f"there is no node named {name}")
        reached, queue = set(), [self.start]
        while queue:
            if (name := queue.pop()) not in reached and name != END:
                reached.add(name)
                queue += self.nodes[name].to
        if lost := set(self.nodes) - reached:
            raise GraphError(f"nothing leads to {', '.join(sorted(lost))}")
        for name, node in self.nodes.items():
            for source in node.after_all:
                if name not in self.nodes[source].to:
                    raise GraphError(f"{name} waits for {source}, but {source} never leads to it")

    def following(self, name: str, state: dict) -> list[str]:
        node = self.nodes[name]
        if not callable(node.then):
            return node.to
        chosen = node.then(state)
        chosen = [chosen] if isinstance(chosen, str) else list(chosen)
        if wrong := [c for c in chosen if c not in node.to]:
            raise GraphError(f"{name} chose {wrong[0]}, which is not in to={node.to}")
        return chosen

    def merge(self, state: dict, updates: dict[str, dict]) -> dict:
        """Apply what the nodes of one step returned. Two nodes may share a key only if it has a reducer."""
        merged, writer = dict(state), {}
        for name, update in sorted(updates.items()):
            for key, value in (update or {}).items():
                if key in self.reducers:
                    merged[key] = self.reducers[key](merged.get(key), value)
                elif key in writer:
                    raise GraphError(f"{writer[key]} and {name} both set '{key}' in one step. Give it a reducer.")
                else:
                    merged[key], writer[key] = value, name
        return merged

    def mermaid(self) -> str:
        lines = ["flowchart TD", f"    start([start]) --> {self.start}"]
        for name, node in self.nodes.items():
            arrow = "-.->" if callable(node.then) else "-->"
            lines += [f"    {name} {arrow} {'finish([end])' if t == END else t}" for t in node.to]
        return "\n".join(lines)
