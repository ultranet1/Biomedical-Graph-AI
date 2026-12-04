from dataclasses import dataclass, field


class GraphBuilder:
    """Nodes and links for the evidence graph in the UI, without duplicates."""

    def __init__(self):
        self.nodes = {}
        self.links = {}

    def node(self, node_id, label, name, **props):
        if not node_id:
            return
        if node_id in self.nodes:
            self.nodes[node_id].update({k: v for k, v in props.items() if v is not None})
        else:
            self.nodes[node_id] = {"id": node_id, "label": label, "name": name or node_id, **props}

    def link(self, source, target, rel_type, **props):
        if source and target and (source, target, rel_type) not in self.links:
            self.links[(source, target, rel_type)] = {"source": source, "target": target, "type": rel_type, **props}

    def merge(self, other):
        for n in (other or {}).get("nodes", []):
            self.node(n["id"], n["label"], n.get("name"), **{k: v for k, v in n.items() if k not in ("id", "label", "name")})
        for l in (other or {}).get("links", []):
            self.link(l["source"], l["target"], l["type"], **{k: v for k, v in l.items() if k not in ("source", "target", "type")})

    def to_dict(self):
        return {"nodes": list(self.nodes.values()), "links": list(self.links.values())}


@dataclass
class ToolResult:
    ok: bool
    title: str
    markdown: str
    data: dict = field(default_factory=dict)
    graph: dict = field(default_factory=lambda: {"nodes": [], "links": []})

    @classmethod
    def not_found(cls, what, text, suggestions=None):
        hint = f" Did you mean: {', '.join(suggestions)}?" if suggestions else ""
        return cls(False, f"{what} not found", f"No {what.lower()} matching '{text}' in the knowledge graph.{hint}")

    def as_dict(self):
        return {"ok": self.ok, "title": self.title, "markdown": self.markdown, "data": self.data, "graph": self.graph}
