"""경보 조건 조합(AND / OR 규칙).

ROI 들의 감지(빨간불 박스의 점등·점멸, 연속 입장 박스의 연속 입장, 통과선의 꼬리물기·역방향·통과)를 '조건'으로 보고,
사용자가 만든 규칙이 맞을 때만 경보를 낸다.

규칙 예)
  {"id": 1, "name": "1번 게이트 무단통과", "logic": "and", "window_sec": 3, "enabled": true,
   "members": [{"kind": "zones", "id": 1}, {"kind": "lines", "id": 1, "cond": "pass"}]}
  - logic "or" : 멤버 중 하나라도 감지되면 경보
  - logic "and": 모든 멤버가 window_sec 초 안에 감지되면 경보
  - 통과선 멤버의 cond: "alarm"(꼬리물기·역방향) / "pass"(모든 통과)

설정 alarm_logic.mode
  - "each"  : ROI 마다 따로 경보 (기본, 예전 방식)
  - "rules" : 위 규칙으로만 경보. 규칙에 맞지 않은 감지는 기록만 남긴다.
"""

LINE_CONDS = {"alarm": "꼬리물기·역방향", "pass": "통과"}
SHORT = {"color": "빨간불", "bright": "흰색면적",
         "zone": "침입", "tailgate": "꼬리물기", "reverse": "역방향", "pass": "통과",
         "entry": "연속입장"}


def member_label(member, cfg):
    kind, rid = member.get("kind"), member.get("id")
    item = next((it for it in cfg.get(kind, []) if it.get("id") == rid), None)
    if item is None:
        return f"(삭제된 ROI {rid})"
    name = item.get("name") or rid
    if kind == "lines":
        return f"{name}[{LINE_CONDS.get(member.get('cond', 'alarm'), '')}]"
    return str(name)


def rule_text(rule, cfg):
    joiner = " AND " if rule.get("logic") == "and" else " OR "
    body = joiner.join(member_label(m, cfg) for m in rule.get("members", [])) or "(대상 없음)"
    tail = f"  ({rule.get('window_sec', 3):g}초 안)" if rule.get("logic") == "and" else ""
    off = "" if rule.get("enabled", True) else "  [꺼짐]"
    return f"{rule.get('name', '')}: {body}{tail}{off}"


def prune_members(cfg):
    """삭제된 ROI 를 규칙에서 빼고, 대상이 없어진 규칙은 지운다."""
    logic = dict(cfg.get("alarm_logic") or {})
    alive = {("zones", z["id"]) for z in cfg.get("zones", [])} | {("lines", ln["id"]) for ln in cfg.get("lines", [])}
    rules = []
    for rule in logic.get("rules", []):
        members = [m for m in rule.get("members", []) if (m.get("kind"), m.get("id")) in alive]
        if members:
            rules.append(dict(rule, members=members))
    logic["rules"] = rules
    return logic


class RuleCombiner:
    def __init__(self, logic_cfg, cooldown_sec=8.0):
        logic_cfg = logic_cfg or {}
        self.mode = logic_cfg.get("mode", "each")
        self.rules = [r for r in logic_cfg.get("rules", []) if r.get("enabled", True) and r.get("members")]
        self.cooldown = float(cooldown_sec)
        self.last = {}
        self.last_fire = {}

    @property
    def active(self):
        return self.mode == "rules" and bool(self.rules)

    @staticmethod
    def matches(member, ev):
        kind = "lines" if ev.get("rule") == "line" else "zones"
        if member.get("kind") != kind or member.get("id") != ev.get("rule_id"):
            return False
        if kind == "lines":
            if member.get("cond", "alarm") == "pass":
                return ev.get("type") == "pass"
            return ev.get("type") in ("tailgate", "reverse")
        return ev.get("type") in ("color", "zone", "entry", "bright")

    def feed(self, detections, t):
        """이번 프레임의 감지 목록 → 조합 경보 목록."""
        out = []
        for rule in self.rules:
            rid = rule.get("id")
            members = rule.get("members", [])
            hits = [(i, ev) for ev in detections for i, m in enumerate(members) if self.matches(m, ev)]
            if not hits:
                continue
            for i, ev in hits:
                self.last[(rid, i)] = (t, ev)
            if t - self.last_fire.get(rid, -1e9) < self.cooldown:
                continue
            if rule.get("logic") == "and":
                window = float(rule.get("window_sec", 3))
                parts = []
                for i in range(len(members)):
                    rec = self.last.get((rid, i))
                    if rec is None or t - rec[0] > window:
                        parts = None
                        break
                    parts.append(rec)
                if parts is None:
                    continue
                for i in range(len(members)):
                    self.last.pop((rid, i), None)  # 다음 경보는 새로 모두 맞아야 함
                detail = "모두 감지: " + " + ".join(
                    f"{ev['name']} {SHORT.get(ev['type'], '')}({tt - t:+.1f}초)" for tt, ev in parts)
            else:
                detail = "감지: " + ", ".join(f"{ev['name']} {SHORT.get(ev['type'], '')}" for _i, ev in hits)
            self.last_fire[rid] = t
            out.append({
                "type": "combo",
                "rule": "combo",
                "rule_id": rid,
                "name": rule.get("name") or f"규칙 {rid}",
                "detail": detail,
                "needs_ai": False,
            })
        return out
