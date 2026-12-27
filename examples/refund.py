"""Handle a refund: check two things at once, ask a person about large amounts, then pay."""

from stategrove import END, Graph, append, pause

graph = Graph(start="read_request", reducers={"log": append})


@graph.node(then=["check_order", "check_fraud"])
def read_request(state):
    return {"log": [f"request for order {state['order']}"]}


@graph.node(then="decide")
def check_order(state):
    return {"delivered": True, "log": ["order was delivered"]}


@graph.node(then="decide")
def check_fraud(state):
    return {"risk": "low", "log": ["fraud risk is low"]}


def route(state):
    return "pay" if state["approved"] else END


@graph.node(then=route, to=["pay", END], after_all=["check_order", "check_fraud"])
def decide(state):
    if state["amount"] <= 50:
        return {"approved": True, "log": ["small amount, approved automatically"]}
    answer = pause(f"Refund {state['amount']} for order {state['order']}? (yes/no)")
    return {"approved": answer == "yes", "log": [f"a person said {answer}"]}


@graph.node()
def pay(state):
    return {"log": [f"paid {state['amount']}"]}
