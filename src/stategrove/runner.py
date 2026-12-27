"""Run a graph step by step and save a checkpoint after each one."""

from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .graph import END, Graph, GraphError, Pause, _answers


class Conflict(RuntimeError):
    """Someone else moved this run forward first."""


@dataclass
class Checkpoint:
    run: str
    step: int
    status: str  # running, paused, failed or done
    state: dict
    next: list[str]
    ran: list[str] = field(default_factory=list)
    finished: dict[str, dict] = field(default_factory=dict)  # nodes of this step that are already done
    questions: dict = field(default_factory=dict)
    answers: dict[str, list] = field(default_factory=dict)
    arrived: dict[str, list[str]] = field(default_factory=dict)
    error: str = ""


class Store:
    """Checkpoints in SQLite. A row is never changed, so the full history stays readable."""

    def __init__(self, path: str | Path = ":memory:"):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE IF NOT EXISTS checkpoints (run TEXT, step INTEGER, data TEXT, "
                        "PRIMARY KEY (run, step))")

    def save(self, checkpoint: Checkpoint) -> Checkpoint:
        try:
            data = json.dumps(asdict(checkpoint))
        except TypeError as error:
            raise GraphError(f"the state must be plain JSON data: {error}") from None
        try:
            with self.db:
                self.db.execute("INSERT INTO checkpoints VALUES (?, ?, ?)", (checkpoint.run, checkpoint.step, data))
        except sqlite3.IntegrityError:
            raise Conflict(f"step {checkpoint.step} of {checkpoint.run} already exists") from None
        return Checkpoint(**json.loads(data))

    def history(self, run: str) -> list[Checkpoint]:
        rows = self.db.execute("SELECT data FROM checkpoints WHERE run = ? ORDER BY step", (run,))
        return [Checkpoint(**json.loads(data)) for (data,) in rows]

    def last(self, run: str) -> Checkpoint:
        if not (history := self.history(run)):
            raise GraphError(f"there is no run named {run}")
        return history[-1]


class Runner:
    def __init__(self, graph: Graph, store: Store | None = None, max_steps: int = 100):
        graph.check()
        self.graph, self.store, self.max_steps = graph, store or Store(), max_steps

    def start(self, run: str, state: dict) -> Checkpoint:
        return self._go(self.store.save(Checkpoint(run, 0, "running", state, [self.graph.start])))

    def resume(self, run: str, answer=None, node: str | None = None) -> Checkpoint:
        """Continue a paused, failed or interrupted run. Finished nodes are not run again."""
        now = self.store.last(run)
        if now.status == "done":
            raise GraphError(f"{run} is already done")
        answers = now.answers
        if now.status == "paused":
            node = node or next(iter(now.questions))
            if answer is None:
                raise GraphError(f"{run} is waiting for an answer: {now.questions[node]}")
            if node not in now.questions:
                raise GraphError(f"{node} has not asked anything")
            answers = {**answers, node: [*answers.get(node, []), answer]}
        left = {k: v for k, v in now.questions.items() if k != node}
        again = Checkpoint(run, now.step + 1, "paused" if left else "running", now.state, now.next, [], now.finished,
                           left, answers, now.arrived)
        again = self.store.save(again)
        return again if left else self._go(again)

    def fork(self, run: str, step: int, new_run: str, change: dict | None = None) -> Checkpoint:
        """Copy a run up to one step under a new name, optionally with a different state, and continue from there."""
        past = [c for c in self.store.history(run) if c.step <= step]
        if not past or past[-1].step != step:
            raise GraphError(f"{run} has no step {step}")
        point = past[-1]
        if self.store.history(new_run):
            raise Conflict(f"{new_run} already exists")
        copy = Checkpoint(new_run, 0, "running", {**point.state, **(change or {})}, point.next, arrived=point.arrived)
        copy = self.store.save(copy)
        return self._go(copy) if copy.next else copy

    def _run_node(self, name: str, state: dict, answers: list):
        token = _answers.set(list(answers))
        try:
            return "ok", self.graph.nodes[name].run(json.loads(json.dumps(state))) or {}
        except Pause as stop:
            return "paused", stop.question
        except Exception as error:
            return "failed", f"{name}: {type(error).__name__}: {error}"
        finally:
            _answers.reset(token)

    def _go(self, now: Checkpoint) -> Checkpoint:
        while now.status == "running":
            if now.step >= self.max_steps:
                raise GraphError(f"{now.run} reached {self.max_steps} steps without finishing")
            todo = [n for n in now.next if n not in now.finished]
            with ThreadPoolExecutor(max(len(todo), 1)) as pool:
                jobs = {n: pool.submit(self._run_node, n, now.state, now.answers.get(n, [])) for n in todo}
                results = {n: job.result() for n, job in jobs.items()}
            finished = {**now.finished, **{n: v for n, (kind, v) in results.items() if kind == "ok"}}
            questions = {n: v for n, (kind, v) in results.items() if kind == "paused"}
            errors = [v for kind, v in results.values() if kind == "failed"]
            if errors or questions:
                now = self.store.save(Checkpoint(
                    now.run, now.step + 1, "failed" if errors else "paused", now.state, now.next, sorted(results),
                    finished, questions, now.answers, now.arrived, "; ".join(errors)))
                continue
            state = self.graph.merge(now.state, finished)
            following, arrived = [], {k: list(v) for k, v in now.arrived.items()}
            for name in now.next:
                for target in self.graph.following(name, state):
                    if target == END or target in following:
                        continue
                    if needed := self.graph.nodes[target].after_all:
                        here = arrived.setdefault(target, [])
                        here += [name] if name not in here else []
                        if set(needed) - set(here):
                            continue
                    following.append(target)
            for name in now.next:  # a second source may complete a join after its first look
                for target in self.graph.following(name, state):
                    if target in following:
                        arrived.pop(target, None)
            now = self.store.save(Checkpoint(now.run, now.step + 1, "running" if following else "done", state,
                                             following, sorted(results), arrived=arrived))
        return now
