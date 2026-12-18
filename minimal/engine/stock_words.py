"""What the visible page says about stock near the buy area: signals only, no decision. Pure functions on a
candidates.Page. Used by rules_stock.py (kept separate so the wording lists are easy to review)."""
import re

# ---------- wording ----------
# "cannot be bought": one alternation per language family; matched on short texts only (a badge, a button, a status line)
_OOS = (
    r"out[ -]of[ -]stock|sold[ -]?out|(?:currently|temporarily|presently) (?:unavailable|out)|no longer (?:available|sold|for sale)|"
    r"not (?:currently )?(?:available|in stock|for sale)|unavailable|discontinued|no stock\b|"
    r"ausverkauft|vergriffen|nicht (?:mehr |sofort |aktuell |derzeit )?(?:lieferbar|verfügbar|vorrätig|auf lager|erhältlich|vorhanden)|"
    r"épuisé|epuisé|rupture de stock|en rupture|indisponible|(?:plus|non|pas) disponible|victime de son succès|"
    r"agotado|sin stock|sin existencias|no disponible|fuera de stock|sin inventario|"
    r"esgotado|indisponível|indisponivel|sem estoque|sem stock|fora de estoque|"
    r"esaurito|non (?:più )?disponibile|non disponibili|"
    r"uitverkocht|niet (?:meer )?(?:op voorraad|leverbaar|beschikbaar|verkrijgbaar)|"
    r"vyprodáno|vyprodané|nedostupn[éýáo]|není (?:skladem|na skladě|v prodeji|dostupn\w+|k dispozici)|prodej ukončen|"
    r"vypredané|nie je (?:skladom|na sklade|dostupn\w+)|"
    r"niedostępn\w+|brak (?:w magazynie|towaru|na stanie|produktu|w sprzedaży)|wyprzedan\w+|"
    r"elfogyott|nincs (?:raktáron|készleten)|nem (?:rendelhető|kapható|elérhető)|készlethiány|"
    r"ni (?:več )?na (?:zalogi|voljo)|razprodano|ni zaloge|"
    r"nema na (?:stanju|zalihi|lageru)|rasprodan[oa]|rasprodato|nije dostup\w+|nedostupno|"
    r"stoc epuizat|indisponibil|nu (?:este|mai este) (?:în|in) stoc|lipsă stoc|"
    r"изчерпан\w*|няма (?:в )?наличност|не е налич\w+|"
    r"нет в (?:наличии|продаже)|нет на складе|распродан\w*|товар закончился|недоступ\w+|снят\w* с (?:продажи|производства)|"
    r"немає в (?:наявності|продажу)|нема в наявності|немає на складі|розпродан\w*|товар закінчився|знят\w* з (?:продажу|виробництва)|"
    r"tükendi|tükenmiştir|stokta (?:yok|bulunmamaktadır)|stoklarımızda (?:yok|bulunmamaktadır)|satışta değil|temin edilemiyor|"
    r"slutsåld|slut i lager|tillfälligt slut|(?:ej|inte) i lager|udsolgt|utsolgt|ikke på lager|"
    r"loppuunmyyty|ei varastossa|loppu varastosta|tilapäisesti loppu|uppselt|ekki til á lager|"
    r"εξαντλημένο|εξαντλήθηκε|μη διαθέσιμο|εκτός αποθέματος|išparduota|nėra sandėlyje|nav noliktavā|izpārdots|nav pieejam\w+|"
    r"läbi müüdud|laost otsas|"
    r"품절|재고\s?없음|판매\s?종료|판매\s?중지|매진|売り切れ|売切れ?|品切れ?|在庫切れ|在庫なし|完売|販売終了|入荷待ち|"
    r"售罄|缺货|缺貨|已售完|售完|无货|無貨|已下架|補貨中|补货中|無庫存|无库存|"
    r"غير متوفر|نفذت الكمية|نفذ من المخزون|غير متاح|انتهى من المخزون|ناموجود|موجود نیست|اتمام موجودی|"
    r"אזל מהמלאי|אזל במלאי|לא במלאי|לא זמין|สินค้าหมด|หมดชั่วคราว|hết hàng|ngừng kinh doanh|stok habis|habis terjual|"
    r"kehabisan stok|tidak tersedia")
OOS_RE = re.compile(rf"(?<![^\W\d_])(?:{_OOS})", re.I)
# stock count of zero: "Zaloga je 0", "Stock: 0", "0 in stock", "Készlet: 0 db", "Skladem 0 ks"
_STOCK_W = (r"stock|in stock|zaloga|zalog[ae]|lager|lagerbestand|bestand|sklad\w*|skladem|készlet\w*|raktár\w*|stan\w*|magazyn\w*|"
            r"voorraad|stoc|stok|наличност|наличии|наявност\w*|остаток|залишок|varasto\w*|saldo|inventario|existencias|estoque|"
            r"disponibilit\w+|availability|quantity available|dostupné množství|množství|kolicina|količina|在庫|재고|库存|庫存")
ZERO_RE = re.compile(rf"(?<![^\W\d_])(?:{_STOCK_W})\s*(?:je|is|:|：|=|-)?\s*[:：]?\s*0(?![\d.,]|\s*%)(?:\s*(?:ks|db|szt|pcs|pc|шт|kom|stk|st|unidades|uds|개|個|件|点))?\b"
                     rf"|(?<![\d.,])0\s*(?:ks|db|szt|pcs|pc|шт|kom|stk|st)?\s*(?:in stock|skladem|na sklad\w*|na stanie|raktáron|na zalogi|auf lager|en stock|op voorraad|в наличии|в наявності)", re.I)
# "can be bought": matched only when the text has no OOS wording
_IN = (
    r"in[ -]stock|items? available|ready to ship|ships? (?:today|now|within)|available now|"
    r"auf lager|sofort (?:lieferbar|verfügbar)|lieferbar|vorrätig|verfügbar|"
    r"en stock|disponible|disponibles|disponibile|disponibili|disponível|disponivel|em estoque|em stock|"
    r"op voorraad|leverbaar|skladem|na skladě|skladom|na sklade|dostupn[éýáo]|"
    r"na stanie|w magazynie|dostępn\w+|raktáron|készleten|rendelhető|na zalogi|na voljo|na stanju|na zalihi|dostupno|"
    r"(?:în|in) stoc|в наличност|налично|в наличии|есть в наличии|в наявності|є в наявності|"
    r"stokta|stokta var|i lager|på lager|varastossa|til á lager|σε απόθεμα|διαθέσιμο|sandėlyje|ir noliktavā|laos|"
    r"재고\s?있음|판매중|在庫あり|在庫有り?|有货|现货|有現貨|現貨|متوفر|موجود|במלאי|มีสินค้า|พร้อมส่ง|còn hàng|tersedia|ready stock")
IN_RE = re.compile(rf"(?<![^\W\d_])(?:{_IN})", re.I)
# pre-order / back-order / made to order: orderable now (the key counts these as in stock)
_PRE = (r"pre-?order|back-?order|made to order|vorbestell\w+|précommande\w*|pré-commande\w*|preventa|pre-venta|pré-venda|preordina\w*|"
        r"előrendel\w+|predobjedn\w+|předobjedn\w+|przedsprzedaż|предзаказ|передзамовлення|ön sipariş|förbeställ\w+|forudbestil\w+|"
        r"予約|예약|预购|預購|预订|預訂")
PRE_RE = re.compile(rf"(?<![^\W\d_])(?:{_PRE})", re.I)
# the buy button
_BUY = (r"add to (?:cart|basket|bag|trolley|order)|add to my (?:cart|basket|bag)|buy (?:now|it now|online)?|purchase|order now|"
        r"in den warenkorb|in den einkaufswagen|jetzt kaufen|kaufen|bestellen|"
        r"ajouter au panier|acheter|commander|añadir al carrito|agregar al carrito|añadir a la cesta|comprar|"
        r"adicionar (?:ao carrinho|à sacola)|aggiungi al carrello|acquista|in winkelwagen|in winkelmand|toevoegen aan winkel\w+|bestel\w*|"
        r"do košíku|vložit do košíku|přidat do košíku|koupit|kúpiť|vložiť do košíka|do košíka|do koszyka|dodaj do koszyka|kup teraz|"
        r"kosárba|megrendel\w*|megveszem|v košarico|dodaj v košarico|u košaricu|dodaj u (?:košaricu|korpu)|kupi|"
        r"adaugă (?:în|in) coș|adauga in cos|cumpără|в корзину|купить|заказать|добавить в корзину|у кошик|в кошик|купити|замовити|"
        r"додати в кошик|добави в количката|купи|sepete ekle|satın al|hemen al|lägg i varukorg\w*|köp|læg i kurv\w*|"
        r"legg i handlekurv\w*|kjøp|lisää ostoskoriin|osta|setja í körfu|προσθήκη στο καλάθι|αγορά|į krepšelį|pirkti|"
        r"pievienot grozam|pirkt|lisa ostukorvi|osta|カートに入れる|カートに追加|購入|장바구니|구매하기|바로구매|"
        r"加入购物车|加入購物車|加入购物袋|加入購物袋|立即购买|立即購買|أضف (?:إلى|الى) السلة|اضافة للسلة|اشتر الآن|افزودن به سبد|"
        r"הוסף לסל|הוספה לסל|ใส่ตะกร้า|หยิบใส่ตะกร้า|ซื้อเลย|thêm vào giỏ|mua ngay|tambah ke (?:keranjang|troli)|beli sekarang")
BUY_RE = re.compile(rf"(?<![^\W\d_])(?:{_BUY})(?![^\W\d_])", re.I)
_NOTIFY = (r"notify me|email me when|let me know when|back in stock|restock|benachrichtig\w+|m'avertir|prévenez[- ]moi|me prévenir|"
           r"être notifié|avísame|avisarme|avise-me|avisar quando|avvisami|obvestite me|powiadom\w*|сообщить о поступлении|"
           r"уведомить|повідомити|gelince haber ver|értesít\w+|hlídat|hlídací pes|strážit|bevaka|giv besked|ilmoita kun|"
           r"mail mij|houd me op de hoogte|再入荷|재입고|到货通知|貨到通知|到货提醒|到貨通知|أعلمني|به من اطلاع بده|موجود شد")
NOTIFY_RE = re.compile(rf"(?<![^\W\d_])(?:{_NOTIFY})", re.I)

