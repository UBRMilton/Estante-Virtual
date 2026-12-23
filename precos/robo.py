"""Robô de teste: lê o preço da caixa de compra de cada livro. Não grava nada."""
import json, os, re, sys, time, urllib.request, urllib.error
from html.parser import HTMLParser

CAIXAS = {"corePriceDisplay_desktop_feature_div", "corePrice_feature_div", "corePrice_desktop"}
VAZIAS = {"area","base","br","col","embed","hr","img","input","link","meta","source","track","wbr"}

class Pagina(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.pilha = []
        self.asin = None
        self.oculto = None
        self.inteiro = ""
        self.centavos = ""
        self.fechado = False

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "input":
            if a.get("id") == "ASIN":
                self.asin = a.get("value")
            if a.get("name") == "items[0.base][customerVisiblePrice][amount]" and self.oculto is None:
                self.oculto = a.get("value")
        if tag not in VAZIAS:
            self.pilha.append((tag, a.get("id", ""), set(a.get("class", "").split())))

    def handle_endtag(self, tag):
        for i in range(len(self.pilha) - 1, -1, -1):
            if self.pilha[i][0] == tag:
                if self.pilha[i][2] & {"priceToPay", "apexPriceToPay"} and self.inteiro:
                    self.fechado = True
                del self.pilha[i:]
                return

    def handle_data(self, texto):
        if self.fechado:
            return
        na_caixa = any(i in CAIXAS for _, i, _ in self.pilha)
        a_pagar = any(c & {"priceToPay", "apexPriceToPay"} for _, _, c in self.pilha)
        if not (na_caixa and a_pagar and self.pilha):
            return
        classes = self.pilha[-1][2]
        if "a-price-whole" in classes:
            self.inteiro += re.sub(r"\D", "", texto)
        elif "a-price-fraction" in classes:
            self.centavos += re.sub(r"\D", "", texto)

def ler(html, asin):
    """Devolve (preço, situação). Nunca pega um preço de fora da caixa de compra."""
    baixo = html.lower()
    if "validatecaptcha" in baixo or "api-services-support@amazon" in baixo:
        return None, "bloqueado"
    p = Pagina()
    p.feed(html)
    if p.asin and p.asin != asin:
        return None, "página de outro produto"
    if p.oculto:
        try:
            v = float(p.oculto)
            if v > 0:
                return round(v, 2), "ok"
        except ValueError:
            pass
    if p.inteiro and len(p.centavos) == 2:
        return float(p.inteiro + "." + p.centavos), "ok"
    return None, "sem preço na caixa de compra"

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
        preco, situacao = (None, erro) if erro else ler(html, l["asin"])
        ok += situacao == "ok"
        seguidos = seguidos + 1 if situacao == "bloqueado" else 0
        valor = f"R$ {preco:.2f}".replace(".", ",") if preco else "-"
        linhas.append(f"| {l['titulo']} | {valor} | {situacao} |")
        print(l["titulo"], valor, situacao, flush=True)
        if seguidos == 3:
            linhas.append("| Parei: 3 recusas seguidas da Amazon | - | - |")
            break
    texto = (f"## {ok} de {len(livros)} preços lidos\n\n| Livro | Preço | Situação |\n|---|---|---|\n"
             + "\n".join(linhas) + "\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8").write(texto)
    print(texto)

if __name__ == "__main__":
    main()
