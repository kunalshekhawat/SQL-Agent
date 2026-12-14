import re

from langchain_core.messages import HumanMessage, SystemMessage

from sql_agent.config import settings
from sql_agent.graph.prompts import SQL_SYSTEM, build_user_prompt, SQL_SYSTEM_BASIC
from sql_agent.guardrails.sql_validator import validate_sql
from sql_agent.guardrails.input import check_question
from sql_agent.guardrails.output import mask_result


def _text(msg) -> str:
    c = msg.content
    if isinstance(c, str):
        return c
    return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in c)


def extract_sql(text: str) -> str:
    blocks = re.findall(r"```(?:sql)?\s*(.*?)```", text, re.S | re.I)
    return (blocks[-1] if blocks else text).strip().rstrip(";")


def format_table(name: str, info: dict) -> str:
    pk = set(info["primary_key"])
    lines = [f'TABLE "{name}"']
    docs = info.get("docs", {})
    for c in info["columns"]:
        line = f'  "{c["name"]}" {c["type"]}' + (" PRIMARY KEY" if c["name"] in pk else "")
        note = docs.get(c["name"].lower())
        lines.append(line + (f"  -- {note}" if note else ""))
    for fk in info["foreign_keys"]:
        lines.append(f'  FOREIGN KEY ({", ".join(fk["columns"])}) '
                     f'REFERENCES "{fk["ref_table"]}" ({", ".join(fk["ref_columns"])})')
    for row in info["sample_rows"]:
        lines.append(f"  -- sample row: {row}")
    for col, vals in info.get("values", {}).items():
        lines.append(f'  -- "{col}" values: {vals}')
    return "\n".join(lines)


def make_nodes(db, llm):
    cache: dict[str, dict] = {}

    async def describe(table: str) -> dict:
        if table not in cache:
            cache[table] = await db.call("describe_table", table_name=table)
        return cache[table]

    async def select_tables(state, tables):
        prompt = (f"Tables: {tables}\nQuestion: {state['question']}\nHint: {state.get('hint', '')}\n"
                  "List the tables needed (include join tables) as one comma-separated line, nothing else.")
        out = _text(await llm.ainvoke([HumanMessage(prompt)]))
        names = {n.strip().strip("\"'`").lower() for n in out.split(",")}
        return [t for t in tables if t.lower() in names] or tables

    async def load_schema(state):
        dialect = (await db.call("get_dialect"))["dialect"]
        tables = await db.call("list_tables")
        if len(tables) > settings.select_threshold:   # only large DBs need table selection
            tables = await select_tables(state, tables)
        infos = {t: await describe(t) for t in tables}
        return {
            "dialect": dialect,
            "schema_text": "\n\n".join(format_table(t, i) for t, i in infos.items()),
            "schema_map": {t.lower(): [c["name"].lower() for c in i["columns"]] for t, i in infos.items()},
            "attempts": 0, "history": [], "error": "",
        }

    async def generate(state):
        system = SQL_SYSTEM_BASIC if settings.basic_prompt else SQL_SYSTEM
        messages = [SystemMessage(system.format(dialect=state["dialect"])),
                    HumanMessage(build_user_prompt(state))]
        out = await llm.ainvoke(messages)
        return {"sql": extract_sql(_text(out))}
    
    def _fail(state, message: str) -> dict:
        return {
            "error": message,
            "attempts": state["attempts"] + 1,
            "history": state["history"] + [{"sql": state["sql"], "error": message}],
        }

    async def validate(state):
        schema = {t: set(cols) for t, cols in state["schema_map"].items()}
        err = validate_sql(state["sql"], state["dialect"], schema)
        return _fail(state, err) if err else {"error": ""}

    async def execute(state):
        res = await db.call("run_query", sql=state["sql"])
        if "error" in res:
            return {**_fail(state, res["error"]), "result": {}}
        if not res["rows"] and settings.retry_on_empty and state["attempts"] == 0:
            msg = ("The query returned 0 rows. Re-check filter values against the sample rows, "
                   "join conditions and identifier quoting.")
            return {**_fail(state, msg), "result": res}
        return {"error": "", "result": res}
    
    async def input_guard(state):
        reason = check_question(state["question"])
        if reason:
            return {"blocked": reason, "answer": f"Request blocked: {reason}"}
        return {"blocked": ""}
    
    async def output_guard(state):
        return {"masked_result": mask_result(state["result"])}
    
    async def synthesize(state):
        r = state["masked_result"]
        prompt = (f"Question: {state['question']}\nSQL: {state['sql']}\nColumns: {r['columns']}\n"
                  f"Rows (first 20): {r['rows'][:20]}\n"
                  "Answer concisely in plain language, using only these rows.")
        return {"answer": _text(await llm.ainvoke([HumanMessage(prompt)]))}

    return {"load_schema": load_schema, "generate": generate, "validate": validate,
            "execute": execute, "input_guard": input_guard,
            "output_guard": output_guard, "synthesize": synthesize}