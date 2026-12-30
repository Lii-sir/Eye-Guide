"""候选排序只帮助比较，不代替用户选择；类型来自供应商元数据，不能从店名猜。"""

import unicodedata


def normalized(value):
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())


def rank_places(places, query):
    query = normalized(query)
    metro = "地铁" in query or "subway" in query or "metro" in query
    entrance = any(word in query for word in ("出入口", "出口", "入口", "entrance", "exit"))
    bus = "公交" in query or "busstop" in query
    base = query
    for suffix in ("地铁站出入口", "地铁站出口", "地铁站入口", "地铁站", "公交车站", "公交站", "subwaystation", "metrostation"):
        if base.endswith(suffix):
            base = base[:-len(suffix)] or query
            break

    def score(indexed):
        index, place = indexed
        name = normalized(place.name)
        core = name
        # 只有类型已知的站点才可去掉站点后缀；旅舍括号中的站名不能获得同等待遇。
        if place.kind in ("metro_station", "bus_stop", "rail_station"):
            for suffix in ("地铁站", "公交车站", "公交站", "subwaystation", "metrostation"):
                if core.endswith(suffix):
                    core = core[:-len(suffix)]
                    break
        exact = name == query or core == base or (entrance and place.kind == "metro_entrance" and bool(base and base in name))
        related = bool(base and base in name)
        type_rank = 0
        if metro:
            preferred = "metro_entrance" if entrance else "metro_station"
            type_rank = 0 if place.kind == preferred else 1 if place.kind in ("metro_station", "metro_entrance") else 2
        elif bus:
            type_rank = 0 if place.kind == "bus_stop" else 1
        return (0 if exact else 1 if related else 2, type_rank, 0 if name == query else 1, index)

    return tuple(place for _, place in sorted(enumerate(places), key=score))
