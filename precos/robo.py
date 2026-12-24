"""Robô de preços: lê o preço do livro novo na caixa de compra e guarda o histórico em precos.json."""
import json, os, re, sys, time, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

CAIXAS = {"corePriceDisplay_desktop_feature_div", "corePrice_feature_div", "corePrice_desktop"}
# lista gravada pelo app (só título e código); a chave abaixo é a pública do site, não é senha
LISTA_URL = ("https://firestore.googleapis.com/v1/projects/estante-virtual-62841/databases/(default)"
             "/documents/publico/desejos?key=AIzaSyBWGEJ7vnEtwX6SKSwno4J7bocrAPxPhdY")
ARQUIVO = "precos.json"
BRASILIA = timezone(timedelta(hours=-3))
VAZIAS = {"area","base","br","col","embed","hr","img","input","link","meta","source","track","wbr"}

class Pagina(HTMLParser):
    """Anota todo preço "a pagar" e todo campo oculto de preço, com o bloco onde estão."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.pilha = []
        self.asin = None
        self.achados = []   # (tipo, valor, ids dos blocos)
        self.aberto = None  # preço visível que está sendo lido
        self.capa = ""

    def blocos(self):
        return [i for _, i, _ in self.pilha if i]

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "input":
            if a.get("id") == "ASIN":
                self.asin = a.get("value")
            if a.get("name") == "items[0.base][customerVisiblePrice][amount]":
                try:
                    v = round(float(a.get("value")), 2)
                    if v > 0:
                        self.achados.append(("oculto", v, self.blocos()))
                except ValueError:
                    pass
        if tag == "img" and a.get("id") in ("landingImage", "imgBlkFront", "ebooksImgBlkFront"):
            u = a.get("data-old-hires") or a.get("src", "")
            if u.startswith("https://m.media-amazon.com/") and not self.capa:
                self.capa = u
        if tag in VAZIAS:
            return
        classes = set(a.get("class", "").split())
        self.pilha.append((tag, a.get("id", ""), classes))
        if self.aberto is None and classes & {"priceToPay", "apexPriceToPay"}:
            self.aberto = {"nivel": len(self.pilha), "inteiro": "", "centavos": "", "texto": "", "blocos": self.blocos()}

    def handle_endtag(self, tag):
        for i in range(len(self.pilha) - 1, -1, -1):
            if self.pilha[i][0] == tag:
                del self.pilha[i:]
                break
        if self.aberto and len(self.pilha) < self.aberto["nivel"]:
            c, self.aberto = self.aberto, None
            valor = None
            if c["inteiro"] and len(c["centavos"]) == 2:
                valor = float(c["inteiro"] + "." + c["centavos"])
            else:
                m = re.search(r"R\$\s*([\d.]+),(\d\d)", c["texto"])
                if m:
                    valor = float(m.group(1).replace(".", "") + "." + m.group(2))
            if valor:
                self.achados.append(("visível", valor, c["blocos"]))

    def handle_data(self, texto):
        if not (self.aberto and self.pilha):
            return
        classes = self.pilha[-1][2]
        if "a-price-whole" in classes:
            self.aberto["inteiro"] += re.sub(r"\D", "", texto)
        elif "a-price-fraction" in classes:
            self.aberto["centavos"] += re.sub(r"\D", "", texto)
        else:
            self.aberto["texto"] += texto

def de_outra_oferta(blocos):
    return any(re.search(r"used|olp|aod", b, re.I) for b in blocos)

def br(v):
    return f"R$ {v:.2f}".replace(".", ",")

def ler(html, asin, extra=None):
    """Devolve (preço, situação, achados). Só vale o preço da oferta de livro novo."""
    baixo = html.lower()
    if "validatecaptcha" in baixo or "api-services-support@amazon" in baixo:
        return None, "bloqueado", []
    p = Pagina()
    p.feed(html)
    if p.asin and p.asin != asin:
        return None, "página de outro produto", []
    if extra is not None:
        extra["capa"] = p.capa
    validos = [a for a in p.achados if not de_outra_oferta(a[2])]
    novos = [a for a in validos if a[0] == "visível" and any(b.startswith("newAccordionRow") for b in a[2])]
    principal = [a for a in validos if a[0] == "visível" and "corePriceDisplay_desktop_feature_div" in a[2]]
    caixa = [a for a in validos if a[0] == "visível" and CAIXAS & set(a[2])]
    ocultos = [a for a in validos if a[0] == "oculto"]
    grupo = novos or principal or caixa or ocultos
    if not grupo:
        return None, "sem preço na caixa de compra", p.achados
    preco = grupo[0][1]
    outros = {a[1] for a in novos + principal + caixa + ocultos} - {preco}
    return preco, "conferir" if outros else "ok", p.achados

def resumo(achados):
    vistos = []
    for tipo, valor, blocos in achados:
        t = f"{br(valor)} {tipo} em {' > '.join(blocos[-3:]) or '?'}"
        if t not in vistos:
            vistos.append(t)
    return "<br>".join(vistos[:8]) or "-"

def baixar(asin):
    pedido = urllib.request.Request("https://www.amazon.com.br/dp/" + asin, headers={
        "User-Agent": "Mozilla/5.0 (compatible; EstanteVirtual-precos/1.0; uso pessoal)",
        "Accept-Language": "pt-BR,pt;q=0.9"})
    try:
        with urllib.request.urlopen(pedido, timeout=30) as r:
            return r.read().decode("utf-8", "replace"), None
    except urllib.error.HTTPError as e:
        return None, "bloqueado" if e.code in (403, 429, 503) else f"erro {e.code}"
    except Exception as e:
        return None, "falha de conexão"

def campo(v):
    return v.get("stringValue", "") if isinstance(v, dict) else ""

def converter_lista(doc):
    """Transforma a resposta do Firestore em [{titulo, asin}]."""
    itens = doc["fields"]["itens"]["arrayValue"].get("values", [])
    livros = []
    for v in itens[:200]:
        f = v.get("mapValue", {}).get("fields", {})
        asin = campo(f.get("asin"))
        if re.fullmatch(r"[A-Z0-9]{10}", asin):
            livros.append({"asin": asin, "titulo": campo(f.get("titulo")) or asin})
    return livros

def lista():
    try:
        with urllib.request.urlopen(LISTA_URL, timeout=30) as r:
            return converter_lista(json.load(r)), "lista do app"
    except Exception as e:
        print("Não li a lista do app:", e)
        caminho = os.path.join(os.path.dirname(__file__), "livros.json")
        return json.load(open(caminho, encoding="utf-8")), "lista reserva (livros.json)"

def falta_ler(dados, livros, agora):
    """Nas tentativas automáticas, só o que ainda não teve preço lido hoje a partir das 10h."""
    corte = agora.replace(hour=10, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
    return [l for l in livros if dados["livros"].get(l["asin"], {}).get("lido_em", "") < corte]

def anotar(dados, asin, titulo, preco, situacao, capa, hoje, hora=None):
    """Guarda a leitura. Se não deu para ler, o último preço fica, com a data dele."""
    item = dados["livros"].setdefault(asin, {"hist": []})
    item["titulo"] = titulo
    item["ultima_tentativa"] = {"data": hoje, "situacao": situacao}
    if capa:
        item["capa"] = capa
    if not preco:
        return
    item.update(preco=preco, data=hoje, situacao=situacao)
    if hora:
        item["lido_em"] = hora
    if situacao == "ok":  # preço duvidoso não entra no histórico
        item["hist"] = [h for h in item["hist"] if h[0] != hoje][-729:] + [[hoje, preco]]

def main():
    livros, origem = lista()
    try:
        dados = json.load(open(ARQUIVO, encoding="utf-8"))
    except FileNotFoundError:
        dados = {"atualizado": None, "livros": {}}
    agora = datetime.now(BRASILIA)
    hoje = agora.strftime("%Y-%m-%d")
    if os.environ.get("SO_PENDENTES"):
        livros = falta_ler(dados, livros, agora)
        if not livros:
            print("Os preços de hoje já foram lidos. Nada a fazer.")
            return
    linhas, ok, lidos, seguidos = [], 0, 0, 0
    for n, l in enumerate(livros):
        if n:
            time.sleep(5)
        html, erro = baixar(l["asin"])
        extra = {}
        preco, situacao, achados = (None, erro, []) if erro else ler(html, l["asin"], extra)
        hora = datetime.now(BRASILIA).isoformat(timespec="seconds")
        anotar(dados, l["asin"], l["titulo"], preco, situacao, extra.get("capa"), hoje, hora)
        ok += situacao == "ok"
        lidos += bool(preco)
        seguidos = seguidos + 1 if situacao == "bloqueado" else 0
        valor = br(preco) if preco else "-"
        titulo = l["titulo"].replace("|", "/").replace("\n", " ")
        linhas.append(f"| {titulo} | {valor} | {situacao} | {resumo(achados)} |")
        print(titulo, valor, situacao, flush=True)
        if seguidos == 3:
            linhas.append("| Parei: 3 recusas seguidas da Amazon | - | - | - |")
            break
    if lidos:
        dados["atualizado"] = hoje
    with open(ARQUIVO, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, separators=(",", ":"))
    texto = (f"## {ok} de {len(livros)} preços sem dúvida ({origem})\n\n| Livro | Preço | Situação | O que havia na página |\n|---|---|---|---|\n"
             + "\n".join(linhas) + "\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8").write(texto)
    print(texto)

if __name__ == "__main__":
    main()
