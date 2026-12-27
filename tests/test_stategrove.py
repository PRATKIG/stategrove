import contextlib
import io
import tempfile
import threading
import unittest
from pathlib import Path

from stategrove import END, Conflict, Graph, GraphError, Runner, Store, append, pause
from stategrove.cli import load, main

EXAMPLE = Path(__file__).parent.parent / "examples" / "refund.py"


def chain(*functions, **options):
    graph = Graph(functions[0].__name__, **options)
    for fn, following in zip(functions, [*(f.__name__ for f in functions[1:]), END], strict=True):
        graph.node(then=following)(fn)
    return graph


class Definition(unittest.TestCase):
    def test_mistakes_are_found_before_running(self):
        def one(state): ...
        def two(state): ...
        missing = Graph("one")
        missing.node(then="nowhere")(one)
        lost = Graph("one")
        lost.node()(one)
        lost.node()(two)
        never = Graph("one")
        never.node(then="two")(one)
        never.node(after_all=["two"])(two)
        for graph, message in ((missing, "no node named nowhere"), (lost, "nothing leads to two"),
                               (never, "never leads to it"), (Graph("x"), "no node named x")):
            with self.assertRaisesRegex(GraphError, message):
                Runner(graph)
        with self.assertRaisesRegex(GraphError, "to="):
            Graph("one").node(then=lambda s: "x")(one)

    def test_router_must_stay_inside_its_options(self):
        graph = Graph("one")

        @graph.node(then=lambda s: "elsewhere", to=[END])
        def one(state): ...

        with self.assertRaisesRegex(GraphError, "chose elsewhere"):
            Runner(graph).start("r", {})


class Running(unittest.TestCase):
    def test_parallel_nodes_really_overlap(self):
        meet = threading.Barrier(2, timeout=2)
        graph = Graph("begin", reducers={"seen": append})

        @graph.node(then=["left", "right"])
        def begin(state): ...

        @graph.node()
        def left(state):
            meet.wait()
            return {"seen": ["left"]}

        @graph.node()
        def right(state):
            meet.wait()
            return {"seen": ["right"]}

        self.assertEqual(Runner(graph).start("r", {}).state, {"seen": ["left", "right"]})

    def test_two_writers_need_a_reducer(self):
        graph = Graph("begin")

        @graph.node(then=["a", "b"])
        def begin(state): ...

        @graph.node()
        def a(state):
            return {"x": 1}

        @graph.node()
        def b(state):
            return {"x": 2}

        with self.assertRaisesRegex(GraphError, "a and b both set 'x'"):
            Runner(graph).start("r", {})

    def test_join_waits_for_the_longer_branch(self):
        ran = []
        graph = Graph("begin")

        @graph.node(then=["short", "long_one"])
        def begin(state): ...

        @graph.node(then="join")
        def short(state): ...

        @graph.node(then="long_two")
        def long_one(state): ...

        @graph.node(then="join")
        def long_two(state): ...

        @graph.node(after_all=["short", "long_two"])
        def join(state):
            ran.append(1)

        self.assertEqual(Runner(graph).start("r", {}).status, "done")
        self.assertEqual(ran, [1])

    def test_loops_stop_at_the_limit(self):
        graph = Graph("again")

        @graph.node(then="again")
        def again(state):
            return {"n": state["n"] + 1}

        with self.assertRaisesRegex(GraphError, "10 steps"):
            Runner(graph, max_steps=10).start("r", {"n": 0})

    def test_nodes_cannot_change_the_state_behind_its_back(self):
        def sneaky(state):
            state["list"].append(1)

        self.assertEqual(Runner(chain(sneaky)).start("r", {"list": []}).state, {"list": []})

    def test_state_must_be_json(self):
        with self.assertRaisesRegex(GraphError, "plain JSON"):
            Runner(chain(lambda_named)).start("r", {})


def lambda_named(state):
    return {"x": object()}


class PauseAndResume(unittest.TestCase):
    def test_survives_a_restart_and_does_not_repeat_finished_work(self):
        work = []
        graph = Graph("begin")

        @graph.node(then=["ask", "expensive"])
        def begin(state): ...

        @graph.node()
        def ask(state):
            return {"answer": [pause("first?"), pause("second?")]}

        @graph.node()
        def expensive(state):
            work.append(1)
            return {"cost": 1}

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "db")
            self.assertEqual(Runner(graph, Store(path)).start("r", {}).questions, {"ask": "first?"})
            self.assertEqual(Runner(graph, Store(path)).resume("r", "a").questions, {"ask": "second?"})
            done = Runner(graph, Store(path)).resume("r", "b")
        self.assertEqual((done.status, done.state), ("done", {"answer": ["a", "b"], "cost": 1}))
        self.assertEqual(work, [1])
        with self.assertRaisesRegex(GraphError, "no run named"):
            Runner(graph).resume("r")

    def test_failed_node_can_be_retried(self):
        broken = [True]

        def first(state):
            return {"a": 1}

        def second(state):
            if broken:
                raise OSError("service is down")
            return {"b": 2}

        runner = Runner(chain(first, second))
        failed = runner.start("r", {})
        self.assertEqual((failed.status, failed.error), ("failed", "second: OSError: service is down"))
        broken.clear()
        self.assertEqual(runner.resume("r").state, {"a": 1, "b": 2})
        with self.assertRaisesRegex(GraphError, "already done"):
            runner.resume("r")

    def test_only_one_resume_wins(self):
        def ask(state):
            return {"x": pause("?")}

        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder, "db"))
            runner = Runner(chain(ask), store)
            stale = runner.start("r", {})
            runner.resume("r", 1)
            with self.assertRaises(Conflict):
                store.save(stale)
            with self.assertRaises(Conflict):
                runner.start("r", {})

    def test_fork_changes_the_past_without_touching_it(self):
        def first(state):
            return {"b": state["a"] + 1}

        def second(state):
            return {"c": state["b"] * 10}

        runner = Runner(chain(first, second))
        runner.start("r", {"a": 1})
        self.assertEqual(runner.fork("r", 1, "what-if", {"b": 5}).state["c"], 50)
        self.assertEqual(runner.store.last("r").state["c"], 20)
        for step, name in ((9, "x"), (1, "what-if")):
            with self.assertRaises((GraphError, Conflict)):
                runner.fork("r", step, name)


class CommandLine(unittest.TestCase):
    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = main([str(a) for a in args])
        return code, out.getvalue()

    def test_refund_example(self):
        with tempfile.TemporaryDirectory() as folder:
            db = ("--db", Path(folder, "db"))
            code, text = self.cli("run", EXAMPLE, "r1", "--state", '{"order": "A7", "amount": 120}', *db)
            self.assertIn("decide asks: Refund 120 for order A7?", text)
            self.assertIn("waiting for an answer", self.cli("resume", EXAMPLE, "r1", *db)[1])
            code, text = self.cli("resume", EXAMPLE, "r1", "--answer", "yes", *db)
            self.assertIn("paid 120", text)
            self.assertIn("check_fraud, check_order", self.cli("history", EXAMPLE, "r1", *db)[1])
            code, text = self.cli("fork", EXAMPLE, "r1", 2, "r2", "--change", '{"amount": 20}', *db)
            self.assertIn("approved automatically", text)
            self.assertEqual(self.cli("history", EXAMPLE, "nope", *db)[0], 2)
        self.assertIn("decide -.-> pay", load(EXAMPLE).mermaid())


if __name__ == "__main__":
    unittest.main()
