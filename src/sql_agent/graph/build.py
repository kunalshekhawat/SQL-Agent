from langgraph.graph import END, START, StateGraph

from sql_agent.graph.nodes import make_nodes
from sql_agent.graph.state import AgentState
from sql_agent.config import settings

def after_validate(state):
    if not state["error"]:
        return "execute"
    return "generate" if state["attempts"] < settings.max_attempts else END


def after_execute(state):
    if not state["error"]:
        return "output_guard"
    return "generate" if state["attempts"] < settings.max_attempts else END

def after_input(state):
    return END if state["blocked"] else "load_schema"

def build_graph(db, llm, synthesize: bool = True):
    n = make_nodes(db, llm)
    g = StateGraph(AgentState)
    g.add_node("input_guard", n["input_guard"])
    g.add_node("load_schema", n["load_schema"])
    g.add_node("generate", n["generate"])
    g.add_node("validate", n["validate"])
    g.add_node("execute", n["execute"])
    g.add_node("output_guard", n["output_guard"])
    g.add_edge(START, "input_guard")
    g.add_conditional_edges("input_guard", after_input, ["load_schema", END])
    g.add_edge("load_schema", "generate")
    g.add_edge("generate", "validate")
    g.add_conditional_edges("validate", after_validate, ["execute", "generate", END])
    g.add_conditional_edges("execute", after_execute, ["generate", "output_guard", END])
    if synthesize:
        g.add_node("synthesize", n["synthesize"])
        g.add_edge("output_guard", "synthesize")
        g.add_edge("synthesize", END)
    else:
        g.add_edge("output_guard", END)
    return g.compile()