<p align="center"><img src="assets/logo.svg" width="88" alt="Stategrove logo"></p>
<h1 align="center">Stategrove</h1>
<p align="center"><b>Runs AI workflows as state machines you can pause and resume</b></p>
<p align="center">
  <a href="https://github.com/PRATKIG/stategrove/actions/workflows/tests.yml"><img src="https://github.com/PRATKIG/stategrove/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
</p>

**Stategrove is a free, open-source state machine for AI agent workflows.** You write each step as a Python function and say what comes next. It saves the state after every step, so a run can wait days for a person, survive a crash, or go back to an earlier step and take another path.

## Quick answers

| Question | Answer |
|---|---|
| **What is Stategrove?** | A free command-line tool and library that runs AI workflows as state machines you can pause and resume |
| **Who is it for?** | Developers whose agent workflow has branches, approvals or steps that must not run twice |
| **What do I give it?** | A Python file with a `Graph` |
| **What do I get?** | A run you can pause, resume, inspect and fork, plus a diagram of the flow |
| **What does it need?** | Python 3.10 or newer, nothing else |
| **Does it cost anything?** | No. It is open source under the MIT license |

**Jump to:** [Why it exists](#why-it-exists) · [Install](#install) · [Examples](#examples) · [How it works](#how-it-works) · [Limits](#limits) · [FAQ](#faq)

## Why it exists

A free-running agent is hard to predict. Many real jobs, such as refunds or onboarding, have a fixed shape with a few decisions in it. A state machine makes that shape visible, so you can test it and explain it.

The trouble starts when a workflow has to wait. If its state is only held by a running program, a restart loses it. Stategrove writes a checkpoint to SQLite after each step, so waiting is free.

## Install

```bash
pip install git+https://github.com/PRATKIG/stategrove
```

It needs Python 3.10 or newer and has no dependencies.

## Examples

The files used here are in the [`examples`](examples) folder.

### See the flow

The same file that runs the workflow draws it.

```mermaid
flowchart TD
    start([start]) --> read_request
    read_request --> check_order
    read_request --> check_fraud
    check_order --> decide
    check_fraud --> decide
    decide -.-> pay
    decide -.-> finish([end])
    pay --> finish([end])
```

### Pause for a person, then continue

The large refund stops and asks. The program ends here. Hours later, a second command brings the answer and the run goes on.

```console
$ stategrove run examples/refund.py order-1042 --state '{"order": 1042, "amount": 180}'
order-1042 is paused at step 3
  decide asks: Refund 180 for order 1042? (yes/no)
{
  "order": 1042,
  "amount": 180,
  "log": [
    "request for order 1042",
    "fraud risk is low",
    "order was delivered"
  ],
  "risk": "low",
  "delivered": true
}
```

```console
$ stategrove resume examples/refund.py order-1042 --answer yes
order-1042 is done at step 6
{
  "order": 1042,
  "amount": 180,
  "log": [
    "request for order 1042",
    "fraud risk is low",
    "order was delivered",
    "a person said yes",
    "paid 180"
  ],
  "risk": "low",
  "delivered": true,
  "approved": true
}
```

### Go back and try another path

Every step is still there. Fork a run from any of them, change a value, and compare what happens.

```console
$ stategrove history examples/refund.py order-1042
  0  running  ran -                      next read_request
  1  running  ran read_request           next check_order, check_fraud
  2  running  ran check_fraud, check_order next decide
  3  paused   ran decide                 next decide
  4  running  ran -                      next decide
  5  running  ran decide                 next pay
  6  done     ran pay                    next -
```

```console
$ stategrove fork examples/refund.py order-1042 2 what-if --change '{"amount": 20}'
what-if is done at step 2
{
  "order": 1042,
  "amount": 20,
  "log": [
    "request for order 1042",
    "fraud risk is low",
    "order was delivered",
    "small amount, approved automatically",
    "paid 20"
  ],
  "risk": "low",
  "delivered": true,
  "approved": true
}
```

### Write a workflow

Nodes return only what changed. A loop is just a route that points backwards.

```python
from stategrove import END, Graph, Runner

graph = Graph(start="shorten")


@graph.node(then=lambda s: END if s["words"] <= 50 else "shorten", to=["shorten", END])
def shorten(state):
    return {"words": state["words"] // 2, "tries": state.get("tries", 0) + 1}


print(Runner(graph).start("demo", {"words": 300}).state)
```

Prints:

```text
{'words': 37, 'tries': 3}
```

## How it works

- Each node gets the state and returns the values that changed.
- Nodes that can run at the same time do. Their changes are merged in a fixed order, so the result does not depend on timing.
- If two parallel nodes write the same value, the run stops with an error, unless you say how to combine them.
- After each step the full state goes into SQLite.
- `pause()` stops the run with a question. `resume` runs that node again with the answer.

## Limits

- A node that pauses runs again from its start when the answer arrives. Keep side effects after the pause.
- State must be JSON: text, numbers, lists and objects.
- One process per run. It is not a distributed queue.

## FAQ

### What is a state machine for AI agents?

A workflow with named steps and fixed routes between them. The model can still make decisions, but only at the points you allow.

### How does human-in-the-loop work here?

Call `pause("question")` in a node. The run is saved and ends. `resume` with an answer continues it, on the same day or a month later.

### What happens after a crash?

Resume the run. It continues from the last checkpoint.

### Can workflows have loops?

Yes. A route may point back to an earlier node. `max_steps` ends a loop that never finishes.

### Does it need a server or a database?

No. Checkpoints go into one SQLite file, which is part of Python.

### Do I need an AI model to use it?

No. Nodes are plain functions. Call a model in the ones that need it.

## Related work

[LangGraph](https://github.com/langchain-ai/langgraph) (MIT) uses the same idea of a graph with shared state and is far larger. For steps that must survive a crash halfway, see [Stepvault](https://github.com/PRATKIG/stepvault).

## More free tools

- [Stepvault](https://github.com/PRATKIG/stepvault) lets AI workflows survive a crash without repeating work
- [Signoffly](https://github.com/PRATKIG/signoffly) makes AI agents ask a person before risky actions
- [Crewlattice](https://github.com/PRATKIG/crewlattice) runs a team of AI agents in parallel with reviews and a shared budget

Found a bug or missing something? [Open an issue](https://github.com/PRATKIG/stategrove/issues).

## About the author

Hi, I'm Prateek. I founded [SettleBuddy](https://settlebuddy.io), one AI app for your whole move to a new country. It covers visas, housing, learning the language and settling in.

Made by **Prateek Singh** ([Instagram](https://www.instagram.com/yours_trulyprateek/)), founder of **SettleBuddy** ([settlebuddy.io](https://settlebuddy.io))
