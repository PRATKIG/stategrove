from __future__ import annotations

import argparse
import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

from . import Checkpoint, Conflict, Graph, GraphError, Runner, Store, __version__


def load(path: str) -> Graph:
    spec = importlib.util.spec_from_file_location(Path(path).stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    graphs = [v for v in vars(module).values() if isinstance(v, Graph)]
    if len(graphs) != 1:
        raise GraphError(f"{path} should define exactly one Graph, found {len(graphs)}")
    return graphs[0]


def as_json(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return text


def show(point: Checkpoint) -> int:
    print(f"{point.run} is {point.status} at step {point.step}")
    for node, question in point.questions.items():
        print(f"  {node} asks: {question if isinstance(question, str) else json.dumps(question)}")
    if point.error:
        print(f"  {point.error}")
    print(json.dumps(point.state, indent=2))
    return int(point.status == "failed")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stategrove", description="Run, pause, resume and rewind agent state machines.")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")
    for name, text in {"draw": "print the graph as a Mermaid diagram", "run": "start a new run",
                       "resume": "continue a paused or failed run", "history": "list every checkpoint",
                       "fork": "copy a run from an earlier step and continue"}.items():
        command = commands.add_parser(name, help=text)
        command.add_argument("graph", help="Python file that defines a Graph")
        if name == "draw":
            continue
        command.add_argument("run")
        command.add_argument("--db", default="stategrove.db", help="checkpoint file")
        if name == "run":
            command.add_argument("--state", default="{}", help="starting state as JSON")
        if name == "resume":
            command.add_argument("--answer", type=as_json, help="answer to the open question, as text or JSON")
            command.add_argument("--node", help="which node to answer, if several are waiting")
        if name == "fork":
            command.add_argument("step", type=int)
            command.add_argument("new_run")
            command.add_argument("--change", default="{}", help="values to change in the state, as JSON")
    args = parser.parse_args(argv)
    try:
        graph = load(args.graph)
        if args.command == "draw":
            graph.check()
            print(graph.mermaid())
            return 0
        runner = Runner(graph, Store(args.db))
        if args.command == "run":
            return show(runner.start(args.run, json.loads(args.state)))
        if args.command == "resume":
            return show(runner.resume(args.run, args.answer, args.node))
        if args.command == "fork":
            return show(runner.fork(args.run, args.step, args.new_run, json.loads(args.change)))
        runner.store.last(args.run)
        for point in runner.store.history(args.run):
            print(f"{point.step:>3}  {point.status:<8} ran {', '.join(point.ran) or '-':<22}"
                  f" next {', '.join(point.next) or '-'}")
        return 0
    except (GraphError, Conflict, OSError, ValueError, sqlite3.Error) as error:
        print(f"stategrove: {error}", file=sys.stderr)
        return 2
