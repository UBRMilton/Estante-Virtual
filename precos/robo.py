"""Robô de teste: lê o preço da caixa de compra de cada livro. Não grava nada."""
import json, os, re, sys, time, urllib.request, urllib.error
from html.parser import HTMLParser

CAIXAS = {"corePriceDisplay_desktop_feature_div", "corePrice_feature_div", "corePrice_desktop"}
VAZIAS = {"area","base","br","col","embed","hr","img","input","link","meta","source","track","wbr"}

class Pagina(HTMLParser):
    """Anota todo preço "a pagar" e todo campo oculto de preço, com o bloco onde estão."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.pilha = []
        self.asin = None
        self.achados = []   # (tipo, valor, ids dos blocos)
        self.aberto = None  # preço visível que está sendo lido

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

def ler(html, asin):
    """Devolve (preço, situação, achados). Só vale o preço da oferta de livro novo."""
    baixo = html.lower()
    if "validatecaptcha" in baixo or "api-services-support@amazon" in baixo:
        return None, "bloqueado", []
    p = Pagina()
    p.feed(html)
    if p.asin and p.asin != asin:
        return None, "página de outro produto", []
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

def main():
    livros = json.load(open(os.path.join(os.path.dirname(__file__), "livros.json"), encoding="utf-8"))
    linhas, ok, seguidos = [], 0, 0
    for n, l in enumerate(livros):
        if n:
            time.sleep(5)
        html, erro = baixar(l["asin"])
        preco, situacao, achados = (None, erro, []) if erro else ler(html, l["asin"])
        ok += situacao == "ok"
        seguidos = seguidos + 1 if situacao == "bloqueado" else 0
        valor = br(preco) if preco else "-"
        linhas.append(f"| {l['titulo']} | {valor} | {situacao} | {resumo(achados)} |")
        print(l["titulo"], valor, situacao, flush=True)
        if seguidos == 3:
            linhas.append("| Parei: 3 recusas seguidas da Amazon | - | - | - |")
            break
    texto = (f"## {ok} de {len(livros)} preços sem dúvida\n\n| Livro | Preço | Situação | O que havia na página |\n|---|---|---|---|\n"
             + "\n".join(linhas) + "\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8").write(texto)
    print(texto)

if __name__ == "__main__":
    main()
