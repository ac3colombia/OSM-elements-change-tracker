#!/usr/bin/env python3
"""Vigilante temático de OSM (AC3).

Vigila «temas»: grupos de relaciones de OpenStreetMap con todos sus miembros
(vías y nodos), por ejemplo los segmentos de la ciclovía dominical de Bogotá o
las restricciones de giro que solo aplican en horario de ciclovía.

Cada corrida:
  1. Baja de Overpass, con UNA consulta por tema, las relaciones, sus vías y
     todos los nodos (rel(...); (._;>>;); out meta;).
  2. Compara con la última copia BUENA: miembros que entran o salen, roles,
     vías que cambian de nodos o de tags, nodos que se mueven más de UMBRAL_M.
  3. Valida que el tema siga sirviendo:
       - restricción de giro: un from, un via y un to; el via toca a from y to.
       - ruta de ciclovía: cuántos tramos sueltos quedan (componentes); si
         aumentan respecto a la copia buena, se avisa.
  4. Si hay cambios, escribe un informe con autor y changeset de cada cambio.
     Si la validación pasa, la copia nueva pasa a ser la buena; si no, se
     conserva la anterior (la que se sigue sirviendo) y el informe lo dice.

Uso:
  python3 -I vigilante.py temas.json [--estado DIR] [--avisar CMD]
  --avisar "python3 -I /home/leonardo/bot_alertas.py --avisar {tema} {archivo}"

Reemplaza la lógica de verifier.sh (una consulta por objeto, overpass-api.de,
correo con mutt). AC3, diciembre de 2026.
"""
import argparse, hashlib, json, math, os, subprocess, sys, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

OVERPASS = "https://overpass.ac3.org.co/api/interpreter"
UMBRAL_M = 1.0          # movimientos menores se consideran ruido
UA = "AC3-vigilante-tematico/0.1"


def overpass(q, intentos=3):
    datos = urllib.parse.urlencode({"data": q}).encode()
    for i in range(intentos):
        try:
            req = urllib.request.Request(OVERPASS, data=datos, headers={"User-Agent": UA})
            r = urllib.request.urlopen(req, timeout=300).read()
            if b"runtime error" in r[:3000] or b"<remark> runtime" in r or b"OSM3S Response" in r[:600]:
                raise RuntimeError("Overpass devolvió un error: " + r[:3000].decode("utf-8", "replace").split("Error</strong>:")[-1][:200])
            return r
        except Exception as e:
            if i == intentos - 1: raise
            time.sleep(30 * (i + 1))


def ids_de_consulta(q):
    """Consulta que devuelve relaciones; se fuerza salida de ids."""
    r = ET.fromstring(overpass("[out:xml][timeout:180];(%s);out ids;" % q.strip()))
    return sorted(int(e.get("id")) for e in r.findall("relation"))


def bajar(ids):
    q = "[out:xml][timeout:300];relation(id:%s);(._;>>;);out meta;" % ",".join(map(str, ids))
    r = ET.fromstring(overpass(q))
    base = r.find("meta").get("osm_base") if r.find("meta") is not None else ""
    def meta(e):
        return {"v": int(e.get("version", 0)), "cs": e.get("changeset"), "u": e.get("user"), "t": e.get("timestamp")}
    def tags(e): return {t.get("k"): t.get("v") for t in e.findall("tag")}
    foto = {"osm_base": base, "rel": {}, "way": {}, "node": {}}
    for e in r.findall("node"):
        foto["node"][e.get("id")] = dict(meta(e), lon=float(e.get("lon")), lat=float(e.get("lat")), tags=tags(e))
    for e in r.findall("way"):
        foto["way"][e.get("id")] = dict(meta(e), nds=[n.get("ref") for n in e.findall("nd")], tags=tags(e))
    for e in r.findall("relation"):
        foto["rel"][e.get("id")] = dict(meta(e), tags=tags(e),
                                         mb=[[m.get("type"), m.get("ref"), m.get("role")] for m in e.findall("member")])
    return foto


def metros(a, b):
    dx = (a["lon"] - b["lon"]) * 111320 * math.cos(math.radians(a["lat"]))
    dy = (a["lat"] - b["lat"]) * 110574
    return math.hypot(dx, dy)


def quien(o): return "%s (changeset %s, %s)" % (o.get("u"), o.get("cs"), (o.get("t") or "")[:16].replace("T", " "))


def huella(foto, w):
    v = foto["way"].get(w)
    if not v: return None
    g = [(round(foto["node"][n]["lon"], 7), round(foto["node"][n]["lat"], 7)) for n in v["nds"] if n in foto["node"]]
    return hashlib.sha1(json.dumps([g, v["tags"]], sort_keys=True).encode()).hexdigest()


def comparar(viejo, nuevo):
    c = []
    for rid in sorted(set(viejo["rel"]) | set(nuevo["rel"]), key=int):
        a, b = viejo["rel"].get(rid), nuevo["rel"].get(rid)
        nom = (b or a)["tags"].get("name", "") if (b or a) else ""
        etiqueta = "Relación %s %s" % (rid, ("«%s»" % nom) if nom else "")
        if a and not b: c.append("%s: ya no aparece (borrada o dejó de cumplir la consulta)." % etiqueta); continue
        if b and not a: c.append("%s: nueva en el tema. %s" % (etiqueta, quien(b))); continue
        if a["v"] == b["v"]: continue
        sa = {(t, r) for t, r, _ in a["mb"]}; sb = {(t, r) for t, r, _ in b["mb"]}
        fuera, dentro = sa - sb, sb - sa
        roles = [(t, r, ra, rb) for (t, r, ra) in a["mb"] for (t2, r2, rb) in b["mb"] if (t, r) == (t2, r2) and ra != rb]
        det = []
        if fuera: det.append("salieron %s" % ", ".join("%s %s" % x for x in sorted(fuera)))
        if dentro: det.append("entraron %s" % ", ".join("%s %s" % x for x in sorted(dentro)))
        if roles: det.append("cambió el rol de %s" % ", ".join("%s %s (%s→%s)" % x for x in roles))
        dt = {k for k in set(a["tags"]) | set(b["tags"]) if a["tags"].get(k) != b["tags"].get(k)}
        if dt: det.append("tags: %s" % ", ".join("%s=%s→%s" % (k, a["tags"].get(k, "∅"), b["tags"].get(k, "∅")) for k in sorted(dt)))
        c.append("%s: %s. %s" % (etiqueta, "; ".join(det) or "cambió el orden de los miembros", quien(b)))
    vias = set(viejo["way"]) & set(nuevo["way"])
    for w in sorted(vias, key=int):
        if huella(viejo, w) == huella(nuevo, w): continue
        a, b = viejo["way"][w], nuevo["way"][w]
        det = []
        if a["nds"] != b["nds"]:
            det.append("cambió su lista de nodos (%d→%d)" % (len(a["nds"]), len(b["nds"])))
        dt = {k for k in set(a["tags"]) | set(b["tags"]) if a["tags"].get(k) != b["tags"].get(k)}
        if dt: det.append("tags: %s" % ", ".join("%s=%s→%s" % (k, a["tags"].get(k, "∅"), b["tags"].get(k, "∅")) for k in sorted(dt)))
        mov = []
        for n in b["nds"]:
            if n in viejo["node"] and n in nuevo["node"]:
                d = metros(viejo["node"][n], nuevo["node"][n])
                if d >= UMBRAL_M: mov.append((d, n))
        if mov:
            d, n = max(mov)
            det.append("se movieron %d nodos, el que más %.1f m (nodo %s, %s)" % (len(mov), d, n, quien(nuevo["node"][n])))
        if det:
            autor = (". Vía editada por " + quien(b)) if a["v"] != b["v"] else ""
            c.append("Vía %s %s: %s%s." % (w, b["tags"].get("name", ""), "; ".join(det), autor))
    return c


def adyacencia(foto, vias):
    """Componentes conexas de un conjunto de vías (por nodos compartidos)."""
    padre = {}
    def raiz(x):
        while padre.setdefault(x, x) != x: x = padre[x]
        return x
    for w in vias:
        nds = foto["way"].get(w, {}).get("nds", [])
        for n in nds: padre[raiz(n)] = raiz(nds[0])
    return len({raiz(foto["way"][w]["nds"][0]) for w in vias if foto["way"].get(w, {}).get("nds")})


def validar(foto, ref=None):
    """Devuelve (problemas [(rid, texto)], componentes_por_relación)."""
    prob, comp = [], {}
    class _P(list):
        rid = None
        def append(self, t): list.append(self, (self.rid, t))
    prob = _P()
    for rid, r in foto["rel"].items():
        t = r["tags"]
        nom = "Relación %s %s" % (rid, t.get("name", ""))
        prob.rid = rid
        if t.get("type") == "restriction" or any(k.startswith("restriction") for k in t):
            fr = [m for m in r["mb"] if m[2] == "from"]; to = [m for m in r["mb"] if m[2] == "to"]
            vi = [m for m in r["mb"] if m[2] == "via"]
            if len(fr) != 1 or len(to) != 1 or len(vi) < 1:
                prob.append("%s: restricción incompleta (from=%d, via=%d, to=%d)." % (nom, len(fr), len(vi), len(to)))
                continue
            for m in fr + to:
                if m[0] == "way" and m[1] not in foto["way"]:
                    prob.append("%s: el miembro %s %s ya no existe." % (nom, m[0], m[1]))
            if vi[0][0] == "node" and fr[0][0] == "way" and to[0][0] == "way":
                n = vi[0][1]
                for m in fr + to:
                    if m[1] not in foto["way"]: continue
                    nds = foto["way"][m[1]]["nds"]
                    if n not in nds:
                        prob.append("%s: la vía %s (%s) ya no toca el nodo via %s." % (nom, m[1], m[2], n))
                    elif n not in (nds[0], nds[-1]):
                        prob.append("%s: el nodo via %s quedó en la mitad de la vía %s (%s), no en un extremo; la vía se debe partir en ese nodo." % (nom, n, m[1], m[2]))
        elif t.get("type") == "route" or t.get("route"):
            vias = [m[1] for m in r["mb"] if m[0] == "way" and m[2] in ("", "forward", "backward")]
            faltan = [w for w in vias if w not in foto["way"]]
            if faltan: prob.append("%s: %d vías miembro no se pudieron bajar (%s)." % (nom, len(faltan), ", ".join(faltan[:5])))
            k = adyacencia(foto, [w for w in vias if w in foto["way"]])
            comp[rid] = k
            if ref and rid in ref and k > ref[rid]:
                prob.append("%s: quedó partida en %d tramos sueltos (antes %d)." % (nom, k, ref[rid]))
    return list(prob), comp


def culpables(viejo, nuevo, rid):
    """Ediciones posteriores a la copia buena en la relación, sus vías y sus nodos."""
    ed = {}
    def mirar(tipo, i):
        a, b = viejo[tipo].get(i), nuevo[tipo].get(i)
        if b and (not a or a["v"] != b["v"]):
            k = (b.get("u"), b.get("cs")); ed.setdefault(k, {"t": b.get("t"), "obj": []})["obj"].append("%s/%s" % ({"rel": "relation"}.get(tipo, tipo), i))
    r = nuevo["rel"].get(rid) or viejo["rel"].get(rid)
    mirar("rel", rid)
    for t, i, _ in (r or {}).get("mb", []) + (viejo["rel"].get(rid) or {}).get("mb", []):
        if t == "way":
            mirar("way", i)
            for n in (nuevo["way"].get(i) or viejo["way"].get(i) or {}).get("nds", []): mirar("node", n)
    # vías miembro que desaparecieron: sin autor en la copia nueva
    return sorted(ed.items(), key=lambda kv: kv[1]["t"] or "", reverse=True)


def mensaje_mapeador(usuario, cs, rel, nombre_rel, problema):
    return ("Hola %s, gracias por tus aportes a OpenStreetMap. Revisando el changeset %s vimos que la relación %s (%s) "
            "quedó con un problema: %s\n"
            "Esa relación la usan las aplicaciones de rutas para la ciclovía de los domingos, así que un error ahí afecta a muchos ciclistas. "
            "¿Podrías revisarla? Si quieres, te ayudamos a corregirla. Puedes verla en https://www.openstreetmap.org/relation/%s "
            "y validarla en JOSM (complemento «relation toolbox») o en https://ra.osmsurround.org/analyzeRelation?relationId=%s\n"
            "Un saludo, AC3 - capítulo de OpenStreetMap en Colombia." % (usuario, cs, rel, nombre_rel, problema.split(": ", 1)[-1], rel, rel))


def correr(nombre, tema, dirb, avisar_cmd):
    os.makedirs(dirb, exist_ok=True)
    fbuena = os.path.join(dirb, nombre + ".buena.json")
    ids = sorted(set(tema.get("ids", [])) | set(ids_de_consulta(tema["consulta"]) if tema.get("consulta") else set()))
    if not ids: print(nombre, ": sin relaciones"); return
    nuevo = bajar(ids)
    if not os.path.exists(fbuena):
        p0, comp = validar(nuevo); nuevo["componentes"] = comp; nuevo["problemas"] = [t for _, t in p0]
        json.dump(nuevo, open(fbuena, "w")); print(nombre, ": primera copia guardada,", len(nuevo["rel"]), "relaciones"); return
    viejo = json.load(open(fbuena))
    cambios = comparar(viejo, nuevo)
    todos, comp = validar(nuevo, viejo.get("componentes"))
    ya = set(viejo.get("problemas", []))
    prob = [(r, t) for r, t in todos if t not in ya]          # solo daños NUEVOS
    modo = tema.get("modo", "danos")                         # danos: avisa solo si algo se rompe
    fav = os.path.join(dirb, nombre + ".avisados.json")
    avisados = set(json.load(open(fav))) if os.path.exists(fav) else set()
    if not prob:
        nuevo["componentes"] = comp; nuevo["problemas"] = [t for _, t in todos]
        json.dump(nuevo, open(fbuena, "w"))
        if os.path.exists(fav): os.remove(fav)
        if modo == "danos" or not cambios:
            print(nombre, ": %d cambios válidos, nada roto (datos hasta %s)" % (len(cambios), nuevo["osm_base"])); return
    elif {t for _, t in prob} <= avisados:
        print(nombre, ": daños ya avisados siguen sin corregir:", len(prob)); return
    lineas = ["%s — %s" % (tema.get("titulo", nombre), time.strftime("%Y-%m-%d")),
              "Datos de OSM hasta %s (antes %s)." % (nuevo["osm_base"], viejo.get("osm_base", "?")), ""]
    if prob:
        lineas += ["[!] RELACIONES DAÑADAS — se sigue usando la copia anterior:"]
        for rid, t in prob:
            lineas.append("• " + t)
            cul = culpables(viejo, nuevo, rid)
            if cul:
                lineas.append("  Ediciones desde la última copia buena:")
                for (u, cs), d in cul[:5]:
                    lineas.append("  - %s, changeset %s (%s): %s" % (u, cs, (d["t"] or "")[:16].replace("T", " "), ", ".join(d["obj"][:4])))
                (u, cs), _ = cul[0]
                nom = (nuevo["rel"].get(rid) or viejo["rel"].get(rid) or {}).get("tags", {}).get("name", "")
                lineas += ["  Mensaje sugerido para comentar en https://www.openstreetmap.org/changeset/%s :" % cs,
                           "  «" + mensaje_mapeador(u, cs, rid, nom, t) + "»"]
        lineas.append("")
    if cambios and modo != "danos":
        lineas += ["Cambios:"] + ["• " + x for x in cambios[:40]]
        if len(cambios) > 40: lineas.append("… y %d más." % (len(cambios) - 40))
    lineas += ["", "Ver cada cambio: https://www.openstreetmap.org/changeset/<número>"]
    finf = os.path.join(dirb, "%s.%s.txt" % (nombre, time.strftime("%Y%m%d-%H%M")))
    open(finf, "w").write("\n".join(lineas))
    if prob:
        json.dump(nuevo, open(os.path.join(dirb, nombre + ".rechazada.json"), "w"))
        json.dump(sorted({t for _, t in prob} | avisados), open(fav, "w"))
    print("\n".join(lineas))
    if avisar_cmd:
        subprocess.run(avisar_cmd.format(tema=nombre, archivo=finf), shell=True)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("temas"); p.add_argument("--estado", default=os.path.expanduser("~/vigilante_osm"))
    p.add_argument("--avisar", default=""); p.add_argument("--solo", default="")
    a = p.parse_args()
    temas = json.load(open(a.temas))
    for n, t in temas.items():
        if a.solo and n != a.solo: continue
        try: correr(n, t, a.estado, a.avisar)
        except Exception as e: print(n, ": ERROR", e, file=sys.stderr)


if __name__ == "__main__":
    main()
