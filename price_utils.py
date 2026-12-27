#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
價錢過濾共用工具（BigGo / PricesAPI 一齊用，避免兩套規則走樣）
- 冷氣關鍵字 / 配件／服務排除
- 型號 boundary-aware 身份比對（拒絕較長前後綴、配件；支援標點／空格／全形）
- 標題標準化 / 價錢轉數字 / HKD 貨幣碼
- 價錢範圍格式化

價錢源範圍：呢套規則用於 BigGo 官方 JSON API 同 `fetch_pricesapi.py` 嘅代碼路徑；
目前網站 `generate_html.best_price` 只用 BigGo → Gemini → legacy Price.com 舊快照，
checkout 冇 `pricesapi_prices.json`（亦冇 workflow 使用 `fetch_pricesapi.py`）。
Price.com.hk 抓取早前已因 Cloudflare anti-bot 放棄，舊快照係歷史後備，唔會因此重啟。
"""
import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
import unicodedata


# 冷氣相關關鍵字（排除 LoRa/RF 模組、相機配件等撞名產品）
# 涵蓋「窗口機 / 分體機 / 流動式 / 淨冷 / 變頻」等唔含「冷氣/空調」嘅同義表述
AC_RE = re.compile(
    r'冷氣|空調|air\s*-?\s*con(ditioner)?|窗口機|窗口式|分體機|分體式|流動機|流動式|'
    r'淨冷|制冷|冷暖|定頻|變頻|匹',
    re.I)

# 配件/服務排除（遙控器、濾網、支架、防塵罩等）
ACC_RE = re.compile(
    r'遙控|濾網|過濾|配件|說明書|支架|擋板|防塵|罩|remote|filter|parts?|cover|bracket',
    re.I)

# 額外服務／零件排除（P0 身份返修新增；只加明顯唔屬於冷氣主機嘅字眼，
# 唔會加入「安裝」「保養」等可能出現喺合法主機標題嘅字）
ACC_EXTRA_RE = re.compile(
    r'維修|清洗|延長保養|去水|排水|雪種|冷媒|銅管|喉管|'
    r'\bservice\b|\binstallation\b|\binstall\b|\bhose\b|\bpipe\b|\bkit\b|'
    r'\baccessor\w*\b|\bmount(?:ing)?\b',
    re.I)

# 型號字元之間允許分隔：空白、標點、符號（NFKC 後）；CJK 等會被換成 sentinel，
# 唔可以被當成 model 內部間隔。
_MODEL_SEP = r'[^\x00A-Za-z0-9]*'
_OPAQUE = '\x00'
# model 同後面／前面以呢啲連接符再駁英數 → 視為較長型號，拒絕
_MODEL_BLOCK_SEP = frozenset('-_/.')
_ASCII_ALNUM_RE = re.compile(r'[A-Z0-9]')


def _is_separator(ch):
    """空白／標點／符號才可做 model 內部間隔；CJK 等字母唔可以。"""
    if ch.isspace():
        return True
    return unicodedata.category(ch)[0] in ('P', 'S', 'Z')


def _boundary_safe(text):
    """NFKC 後：ASCII 英數保留；空白／標點／符號保留；其餘（CJK 等）轉 sentinel。"""
    chars = []
    for ch in text:
        if ch.isascii() and ch.isalnum():
            chars.append(ch)
        elif _is_separator(ch):
            chars.append(ch)
        else:
            chars.append(_OPAQUE)
    return ''.join(chars)


def _norm_model_chars(s):
    """NFKC + 只留 A-Z0-9（同 crawl_utils.norm_model 等價；本模組唔 import 佢）。"""
    text = unicodedata.normalize('NFKC', str(s or '')).upper()
    return re.sub(r'[^A-Z0-9]', '', text)


def norm_title(s):
    """標題標準化：NFKC（全形→半形）+ 只留英數、轉大寫（精確型號比對用）"""
    text = unicodedata.normalize('NFKC', str(s or '')).upper()
    return re.sub(r'[^A-Z0-9]', '', text)


# Whole-unit offers only. Keep combined indoor/outdoor sets and series names.
NON_UNIT = re.compile(
    r'隔[塵尘]網|隔尘网|滤网|二手|翻新機|陳列品|展示品|'
    r'\b(?:used|pre[- ]?owned|second[- ]?hand|refurbished)\b|'
    r'(?:淨售|只售|單售|單賣|淨賣|只賣|只限|淨)(?:室[內内外]機|[前後]機)|'
    r'(?:室[內内外]機|[前後]機)\s*(?:單售|單賣|一部|only)|'
    r'\b(?:indoor|outdoor)\s+unit\s+only\b', re.I)


def excluded_offer(title):
    t = unicodedata.normalize('NFKC', title)
    if NON_UNIT.search(t):
        return True
    if re.search(r'室[內内外]機系列', t):
        return False
    indoor = re.search(r'前機|室[內内]機', t)
    outdoor = re.search(r'後機|室外機', t)
    return bool(indoor) != bool(outdoor)


# Six-digit display contract. Larger values require manual verification.
MIN_QUOTE = 1_200
MAX_QUOTE = 999_999


def snapshot_amount(value):
    """Return the lower bound only for a positive, ordered HKD range."""
    if not isinstance(value, str):
        return None
    number = r'(?:[0-9]{1,3},[0-9]{3}|[0-9]{1,6})'
    match = re.fullmatch(rf'\$?({number})(?:-({number}))?起?', value.strip())
    if not match:
        return None
    lo, hi = (int((part or match[1]).replace(',', '')) for part in match.groups())
    return lo if MIN_QUOTE <= lo <= hi <= MAX_QUOTE else None


NEW = re.compile(r'全新|原封未開|未開封|(?<![a-z])brand[ -]?new(?![a-z])|(?<![a-z])new(?![a-z]|[ -]*(?:model|series|design|version|style|generation|territories|york))', re.I)
UNIT = re.compile(r'冷氣機|窗口機|分體機|空調機?|air[ -]?conditioner\b', re.I)
UNSUITABLE = re.compile(
    r'二手|中古|翻新|翻修|陳列|展示|樣[品機]|(?<!未)開箱|已拆|已開封|開封品|二手機|二手貨|九成新|自用|拆封品|拆機|舊機|曾用|使用過|用過|'
    r'近新|成半?新|[0-9一二三四五六七八九]成|使用痕|少用|用咗|用左|曾使用|已使用|自取拆卸|拆自|拆下|'
    r'外殼|外壳|內膽|底盤|底座|葉片|出風板|風輪|風機馬達|電子板|控制板|控制器|面板|感應器|'
    r'隔塵|隔尘|濾芯|滤芯|網罩|防水套|排風管|排氣管|窗封|清潔|洗機|安裝券|優惠券|現金券|禮券|'
    r'(?:淨|只|單|僅|代|專業)安裝|安裝(?:工資|報價|套餐)|維護|上門檢查|零件機|故障機|壞機|'
    r'(?<![a-z])(?:casing|housing|shell|blower|blade|voucher|coupon|controller|board|worn|unboxed|as[ -]new)(?![a-z])|'
    r'近乎|近全新|幾乎|接近|如新|如全新|非全新|不是|並非|[一二三四五六七八九1-9]成新|'
    r'(?<!\d)[1-9]\d?(?:\.\d+)?\s*%\s*(?:全?新|(?:brand[ -]?)?new)|全新款|全新型|全新系列|全新設計|'
    r'零件|配件|零配|零售部件|翻新品|原裝拆|後備零件|安裝服務|冷氣清潔|清潔劑|清潔套|替換|代用|適用|拆售|散賣|淨售|單售|單賣|只售|淨內機|淨外機|(?<!室)[內外]機|主板|電路板|壓縮機|風扇|摩打|馬達|扇葉|搖控|遙控|安裝費|訂金|按金|月租|收購|'
    r'淨機殼|機殼|機架|窗架|風隔|風葉|出風口|接水盤|接水盆|電容|感溫器|室內機或室外機|前機或後機|不含|不包(?:室|前機|後機)|'
    r'(?<![a-z])(?:like[ -]?new|almost|nearly|not|used|preowned|refurb\w*|renewed|exhibition|demo|display|'
    r'open[ -]?box|second[ -]?hand|replacement|for parts|spares?|reconditioned|compressor|pcb|fan|motor|thermostat|capacitor|deposit|rental)(?![a-z])', re.I)


def unit_search_query(model):
    # Keyword-free retrieval: model identity only.
    return model.strip()


# Normalize descriptions for exclusions. Never normalize away model boundaries.
_DESCRIPTION_MAP = str.maketrans({
    '遥':'遙', '摇':'搖', '机':'機', '气':'氣', '调':'調', '内':'內', '单':'單',
    '网':'網', '尘':'塵', '滤':'濾', '电':'電', '压':'壓', '风':'風', '卖':'賣',
    '净':'淨', '后':'後', '仅':'僅', '旧':'舊', '换':'換', '装':'裝', '开':'開',
    '过':'過', '陈':'陳', '样':'樣', '维':'維', '护':'護', '适':'適', '体':'體',
    '壳':'殼', '轮':'輪', '预':'預', '订':'訂', '发':'發', '撑':'撐',
    '无':'無', '挂':'掛',
    '盘':'盤', '标':'標', '连':'連', '费':'費', '门':'門', '洁':'潔', '线':'線',
})
_CJK_GAP = re.compile(r'(?<=[\u3400-\u9fff0-9])[\s·.\-_/\u200b-\u200d]+(?=[\u3400-\u9fff])')
_REMOTE_FEATURE = re.compile(r'(?<=分體機)\s*\[(冷暖|淨冷)遙控型\]')
_WINDOW_UNIT = re.compile(r'窗口(?:式)?(?:冷氣|空調)機')
# A rating between the exact model and the window-unit description is not a suffix.
_WINDOW_HP = re.compile(r'-(?:3/4|[1-3](?:\.5)?)匹-?窗口(?:式)?(?:冷氣|空調)機')
_WINDOW_GAS = re.compile(
    r'(?<![A-Z0-9])R32(?:環保)?雪種(?=窗口|定頻|變頻|\s*[(\[])', re.I)

_BUNDLED = re.compile(
    # Do not backtrack from 遙控器套 to 遙控 or from remote control case to remote.
    r'(?:附送?|附帶|附有|連同|連|隨機附|配備|含|包|\+)\s*(?:原裝)?(?:無線)?[遙搖]控器?'
    r'(?!器|\s*(?:[套殼架型]|保護|防塵|收納|矽膠|膠套|掛架|支架|底座|專用|電池|配件|替換|更換|單售|only\b))|'
    r'\b(?:with|includes?|including)\s+(?:(?:a|free|original|standard|wireless)\s+)*'
    r'(?:remote(?:\s+control)?(?!\s+control\b)|installation)\b'
    r'(?!\s+(?:only|kit|fee|case|cover|holder|sleeve|service|voucher))', re.I)
_EXCLUDE_MORE = re.compile(
    r'(?<!未)拆封|(?<!未)開過|(?<!未)開盒|已開|試用|試機品|样品|陳列|翻新|返修|瑕疵|清貨樣辦|樣辦|展品|外觀損|展示|拆售|淨安裝|單安裝|'
    r'\b(?:ex[ -]?display|repaired|refurb|returned|outlet sample|unsealed|opened|damaged|renewed|second[ -]?hand)\b|'
    r'安裝架|電源線|顯示板|膠蓋|窗框|防滴水膠墊|地腳膠|導風板|風向板|風向葉|水泵|傳感器|'
    r'樣板|示範品|用了[半一二三四五六七八九十0-9]|九[一二三四五六七八九]新|(?<![0-9])9[0-9]新|舊貨|'
    r'\b(?:pre[ -]?loved|for repair|power cord|mounting frame|control panel|air deflector)\b|'
    r'2手|貳手|已用|已安裝|裝過|用開|使用中|曾裝|再生機|示範機|試用機|試過|拆屋|'
    r'只剩|只賣|只供|只限包裝|包裝盒|空盒|紙箱|安裝人工|安裝工料|安裝服務|'
    r'安裝支撐|支撐架|底架|冷凝器|蒸發器|散熱器|滾筒|接水碟|背板|'
    r'(?:前機|後機|室[內外]機)(?:單獨|獨立出售|二選一)|'
    r'\b(?:condenser|evaporator|empty box|packaging only|pre[ -]owned|previously installed)\b', re.I)


def _facts_compatible(row):
    """Missing flags are allowed only because we also require an explicit new-unit title."""
    if not isinstance(row, dict):
        return False
    for key, value in row.items():
        name = str(key).replace('_', '').replace('-', '').casefold()
        token = str(value).strip().casefold()
        if name in ('condition', 'itemcondition', 'productcondition') and token not in (
                'new', 'brand new', 'brand-new', '全新', '全新行貨', '全新行货',
                'newcondition', 'https://schema.org/newcondition'):
            return False
        if name in ('isoffline', 'isexpired', 'isnotfound', 'ismultipleproduct', 'used', 'isused', 'refurbished', 'isrefurbished', 'secondhand',
                    'issecondhand', 'preowned', 'ispreowned') and token not in ('false', '0', 'no'):
            return False
        if name in ('isnew', 'isbrandnew') and token not in ('true', '1', 'yes'):
            return False
        if name in ('currency', 'currencycode', 'pricecurrency') and token not in ('hkd', 'hk$', '港幣', '港币'):
            return False
    return True


def new_unit(title, model, row):
    return unit_rejection(title, model, row) is None


RETAIL = frozenset(('hk_mall_hktvmall', 'hk_ec_fortress', 'hk_ec_yoho',
                    'hk_ec_hksuning', 'hk_ec_pricerite', 'hk_ec_cyeshop',
                    'hk_ec_jd'))
RESALE = re.compile(r'(?:^|_)(?:bid|auction|used|resale|secondhand)(?:_|$)|carousell|dcfever|facebook|ebay', re.I)
INSTALL = re.compile(r'(?<!不)(?:包|連|含|附送|送|加|[+])\s*(?:窗口機|分體機)?(?:基本|標準|普通|免費)?安裝|(?:with|includes?|free|[+])\s*(?:free )?(?:standard |basic )?installation', re.I)


def includes_install(title):
    return bool(INSTALL.search(unicodedata.normalize('NFKC', title).translate(_DESCRIPTION_MAP)))


_REFRIGERANT_SERVICE = re.compile(
    r'加注|充填|補充|加雪種|補雪種|雪種費|雪種罐|補漏|灌注|加R32|補R32|加R410A|補R410A', re.I)
_REFRIGERANT_FEATURE = re.compile(
    r'(?<![A-Z0-9])(?:R32|R410A)\s*(?:環保)?雪種|環保雪種', re.I)
_WHOLE_UNIT_REMOTE = re.compile(
    r'無[遙搖]控(?:型)?|'
    r'(?:淨冷|冷暖|抽濕|獨立抽濕|定頻|變頻|Wifi|Wi-Fi|無線|智能|手機|全能)*[遙搖]控(?:型|系列)(?!器)|'
    r'(?:淨冷|冷暖|抽濕|獨立抽濕|定頻|變頻|Wifi|Wi-Fi|無線)[遙搖]控'
    r'(?=窗口|分體|視窗|定頻|變頻|淨冷|冷暖|抽濕|附抽濕|空調|冷氣|R32|R410A|\s*[(\[)\]]|$|[,，+])|'
    r'(?<!單售)(?<!萬用)(?<!配件)(?<!原裝)[遙搖]控'
    r'(?=窗口|分體|視窗|定頻|變頻|淨冷|冷暖|抽濕|R32|R410A|\d+(?:/\d+)?匹)',
    re.I)
_WHOLE_UNIT_TECH = re.compile(
    r'(?:變頻|逆變器)壓縮機|(?:直流|變頻|無刷|靜音)摩打|'
    r'(?:上下|左右|廣角|雙|多角度|立體|自動)出風口|'
    r'舊機一換一|(?:包|連|免費|可|代)?(?:拆走|拆除|清走|回收)舊機|除舊服務',
    re.I)


def _screen_product(description, model):
    """Mask features only for exclusion checks. Keep the original for identity and storage."""
    if _WINDOW_UNIT.search(description):
        description = re.sub(r'(?<=淨冷)遙控(?=窗口式冷氣機)', ' ', description, count=1)
    if not _REFRIGERANT_SERVICE.search(description):
        description = _REFRIGERANT_FEATURE.sub(' ', description)
    description = _WHOLE_UNIT_TECH.sub(' ', description)
    if '遙控型' in description:
        pair = unicodedata.normalize('NFKC', str(model or '')).upper().split('/')
        if len(pair) == 2:
            indoor, outdoor = map(norm_title, pair)
            span = _find_model_span(description, model)
            if (span and indoor != outdoor and all(len(part) >= 4 and re.search('[A-Z]', part)
                                                    and re.search('[0-9]', part)
                                                    for part in (indoor, outdoor))):
                start, end, text = span
                if list(map(norm_title, text[start:end].split('/'))) == [indoor, outdoor]:
                    description = _REMOTE_FEATURE.sub(r' [\1]', description, count=1)
    # Remove positively bundled extras first so "連遙控器" is masked safely before
    # feature-word masking checks the remainder.
    description = _BUNDLED.sub(' ', description)
    return _WHOLE_UNIT_REMOTE.sub(' ', description)


def rejection_evidence(row, reason, model=None):
    """Local audit details for the first failed gate. Never copied into price rows."""
    if reason == 'invalid-facts':
        return sorted(k for k, value in row.items() if not _facts_compatible({k: value}))
    if reason == 'excluded-product':
        description = unicodedata.normalize('NFKC', row['title']).translate(_DESCRIPTION_MAP)
        remaining = _screen_product(_CJK_GAP.sub('', description), model)
        return sorted({m.group() for pattern in (UNSUITABLE, _EXCLUDE_MORE, ACC_RE,
                                                 ACC_EXTRA_RE, NON_UNIT)
                       for m in pattern.finditer(remaining)})
    return []


def _without_pair_label(text, start, model):
    """Only discount one leading retail label before an exact catalogue pair."""
    parts = unicodedata.normalize('NFKC', str(model)).upper().split('/')
    if len(parts) != 2:
        return text[:start]
    indoor, outdoor = map(norm_title, parts)
    prefix = text[:start]
    if (len(indoor) < 4 or len(outdoor) < 4 or indoor == outdoor
            or not all(re.search('[A-Z]', x) and re.search('[0-9]', x)
                       for x in (indoor, outdoor))):
        return prefix
    labels = {parts[0].strip(), indoor}
    if (re.fullmatch(r'(?:G(?:SC|IH|IC|IMC)\d{2}UZ|GSAF\d{2}DB)E', indoor)
            and outdoor == indoor[:-1] + 'C'):
        labels.add(indoor[:-1])
    if re.fullmatch(r'42QHE\d{3}VS', indoor) and outdoor == '38' + indoor[2:]:
        labels.add('42/' + outdoor)
    # Keep the brand, description and every other code for ambiguity checks.
    labels = '|'.join(map(re.escape, sorted(labels)))
    if indoor.startswith('RAK') and outdoor == 'RAC' + indoor[3:]:
        prefix = re.sub(r'^HITACHI\s*日立\s+', '', prefix, count=1)
        prefix = re.sub(r'纖巧型\(\d{3}\s*MM\)', '纖巧型', prefix, count=1)
    return re.sub(r'^(三菱重工\s+)?(?:' + labels + r')(?=\s)', r'\1', prefix, count=1)


def _strip_same_model(text, model):
    """Remove additional exact boundary-safe occurrences of the target model only."""
    current = text
    for _ in range(4):
        span = _find_model_span(current, model)
        if not span:
            break
        start, end, normalized = span
        current = normalized[:start] + ' ' + normalized[end:]
    return current


# Across all 1,680 EMSD models, only ASW-09B6/CAR3 and ASW-09B6/CDR3 share an indoor code.
AMBIGUOUS_SPLIT_INDOORS = frozenset(('ASW09B6',))


def split_indoor_model(model):
    """Return the indoor unit code for a split pair only when it uniquely maps in EMSD."""
    parts = unicodedata.normalize('NFKC', str(model or '')).split('/')
    if len(parts) != 2:
        return None
    raw_indoor, raw_outdoor = parts[0].strip(), parts[1].strip()
    indoor, outdoor = norm_title(raw_indoor), norm_title(raw_outdoor)
    if (len(indoor) < 4 or len(outdoor) < 4 or indoor == outdoor
            or indoor in AMBIGUOUS_SPLIT_INDOORS):
        return None
    if not (re.search('[A-Z]', indoor) and re.search('[0-9]', indoor)):
        return None
    return raw_indoor


def unit_rejection(title, model, row):
    """Trusted retailers can omit positive keywords and outdoor code for unique split indoors."""
    if not isinstance(title, str) or not _facts_compatible(row):
        return 'invalid-facts'
    t = unicodedata.normalize('NFKC', title).strip()
    description = _CJK_GAP.sub('', t.translate(_DESCRIPTION_MAP))
    source = row.get('nindex', '')
    if not isinstance(source, str) or RESALE.search(source):
        return 'resale-channel'
    is_retail = source in RETAIL
    matched_target = model
    if not model_in_title(t, model):
        indoor = split_indoor_model(model) if is_retail else None
        if indoor and model_in_title(t, indoor):
            matched_target = indoor
        else:
            return 'different-model'
    if not is_retail and not NEW.search(description):
        return 'new-unconfirmed'
    if not is_retail and (not UNIT.search(description) or t.endswith('...')):
        return 'incomplete-title'
    # Only remove positively bundled extras and whole-unit feature words.
    # Standalone accessories, services, and disqualifying language stay excluded.
    remaining = _screen_product(description, matched_target)
    if is_retail:
        if (UNSUITABLE.search(remaining) or _EXCLUDE_MORE.search(remaining)
                or ACC_RE.search(remaining) or ACC_EXTRA_RE.search(remaining)
                or excluded_offer(remaining)):
            return 'excluded-product'
    elif (UNSUITABLE.search(remaining) or _EXCLUDE_MORE.search(remaining)
            or not is_ac_title(remaining, model)):
        return 'excluded-product'
    sides = set(re.findall(r'\b(indoor|outdoor)[\s_-]+unit\b', description.lower()))
    if len(sides) == 1 or re.search(r'\b(?:indoor|outdoor)[\s_-]+unit[\s_-]+only\b', description, re.I):
        return 'single-unit'
    span = _find_model_span(t, matched_target)
    if span is None:
        return 'different-model'
    start, end, text = span
    suffix = text[end:]
    # One parenthesised repeat of the same window model, never another SKU.
    if '/' not in matched_target and _WINDOW_UNIT.search(text):
        repeat = re.escape(norm_title(matched_target)) + '|' + re.escape(str(matched_target).strip().upper())
        suffix = re.sub(rf'(?:\((?:{repeat})\)|\[(?:{repeat})\])$', '', suffix, count=1)
    rest = _without_pair_label(text, start, matched_target) + ' ' + suffix
    rest = _strip_same_model(rest, matched_target)
    rest = re.sub(r'(?<![A-Z0-9])(?:R32|R410A|\d+(?:\.\d+)?(?:BTU|HP|KW|HZ|V|MM|CM))(?![A-Z0-9])', '', rest)
    if re.search(r'[A-Z][-_.]?\d|\d[-_.]?[A-Z]|/\s*\d{3,}', rest):
        return 'ambiguous-model'
    return None


def verified_amounts(row, model, *, installed=None):
    """Recheck each offer independently. Never infer prices between endpoints."""
    if not _facts_compatible(row) or not isinstance(row.get('quotes'), list):
        return []
    amounts = []
    seen = set()
    for offer in row['quotes']:
        if not isinstance(offer, dict) or not new_unit(offer.get('matchedTitle'), model, offer):
            continue
        if 'nindex' in offer and not re.fullmatch(r'hk_\S+', str(offer['nindex'])):
            continue
        amount = num_price(offer.get('amount'))
        bundled = includes_install(offer['matchedTitle'])
        key = (offer.get('nindex'), amount, bundled)
        if amount is not None and key not in seen and (installed is None or installed == bundled):
            seen.add(key)
            amounts.append(amount)
    return sorted(amounts)


def verified_price(row, model):
    if isinstance(row, dict) and 'quotes' in row:
        plain = verified_amounts(row, model, installed=False)
        return format_price_range(plain or verified_amounts(row, model, installed=True)) or None
    if not isinstance(row, dict) or not new_unit(row.get('matchedTitle'), model, row):
        return None
    if 'nindex' in row and not re.fullmatch(r'hk_\S+', str(row['nindex'])):
        return None
    if not NEW.search(unicodedata.normalize('NFKC', row['matchedTitle'])):
        return None
    amount = snapshot_amount(row.get('price'))
    if amount is None:
        return None
    # A legacy range only documents its cheapest offer.
    return f'${amount:,}起' if '-' in row['price'] else row['price']


def raw_amount(value):
    """Validate provider syntax separately from the minimum retail price."""
    if isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
    except (ValueError, InvalidOperation):
        return None
    return amount if amount.is_finite() and 0 < amount <= MAX_QUOTE else None


def num_price(p):
    """Filter each HKD offer before rounding it for display."""
    amount = raw_amount(p)
    return round(amount) if amount is not None and amount >= MIN_QUOTE else None


def currency_code(v):
    """貨幣碼標準化（PricesAPI 用；只保留 A-Z）"""
    return re.sub(r'[^A-Z]', '', str(v or '')).upper()


def format_price_range(prices):
    """價錢範圍文字：$2,500-3,680 / $2,500起"""
    if not prices:
        return ''
    lo, hi = min(prices), max(prices)
    return f'${lo:,}-{hi:,}' if hi > lo else f'${lo:,}起'


def model_in_title(title, model):
    """Boundary-aware 型號身份比對（fail-closed）。

    - model 嘅英數字之間可以用任意非英數分隔（`RC-N1219V`／`RC N1219V`／
      `RC／N1219V`／全形 `ＲＣ－Ｎ１２１９Ｖ` 都當同一型號）；
    - 前後緊貼英數字 → 拒絕（`RC-N1219VX`、`XRC-N1219V`、`RC-N12190V`）；
    - 前後係 `-`／`_`／`/`／`.` 連接符而再接英數字 → 當較長型號，拒絕
      （`RC-N1219V-PAC` 拒絕；`RC-N1219V 1匹`／`RC-N1219V（窗口機）` 允許，
      因空格／中文括號分隔唔算型號延續）；
    - model 少於 4 個英數字 → 拒絕（同 BigGo／PricesAPI 上游 `len(nm) < 4` 一致，
      fail-closed；直接呼叫者亦唔應放寬）；
    - 逐個 candidate match 檢查前後綴守則：標題可以同時有「較長變體」同一個獨立
      合法型號（例：`RC-N1219V-PAC / RC-N1219V 窗口冷氣機`），只要任何一個 candidate
      通過守則就 True；全部 candidate 都係較長變體 → False。
    """
    return _find_model_span(title, model) is not None


def _find_model_span(title, model):
    """回傳 (start, end, text)；text 係 NFKC＋大寫後可讀文字，冇合法 candidate 回 None。"""
    nm = _norm_model_chars(model)
    if len(nm) < 4:
        return None
    text = unicodedata.normalize('NFKC', str(title or '')).upper()
    if not text:
        return None
    safe = _boundary_safe(text)
    core = _MODEL_SEP.join(re.escape(ch) for ch in nm)
    pattern = re.compile(r'(?<![A-Z0-9])' + core + r'(?![A-Z0-9])')
    for match in pattern.finditer(safe):
        start, end = match.span()
        if start > 0 and safe[start - 1] in _MODEL_BLOCK_SEP \
                and start >= 2 and _ASCII_ALNUM_RE.fullmatch(safe[start - 2]):
            continue
        if end < len(safe) and safe[end] in _MODEL_BLOCK_SEP \
                and end + 1 < len(safe) and _ASCII_ALNUM_RE.fullmatch(safe[end + 1]) \
                and not _WINDOW_HP.match(text, end):
            continue
        return start, end, text
    return None


def model_excerpt(title, model, limit=200):
    """回傳包含已匹配型號嘅 bounded excerpt（NFKC／大寫正規化）；否則 None。

    - excerpt 只證明 identity 匹配嘅文字基礎，唔代表價格正確；
    - 型號本身長過 `limit`、或搵唔到合法匹配 → None（唔會聲稱有 identity 證據）。
    """
    found = _find_model_span(title, model)
    if not found:
        return None
    start, end, text = found
    if end - start > limit:
        return None
    if len(text) <= limit:
        return text
    window_start = max(0, end - limit)
    return text[window_start:window_start + limit]


def is_ac_title(title, model_norm):
    """型號 boundary-aware 匹配 + 冷氣關鍵字 + 配件／服務排除（BigGo/PricesAPI 同一規則）"""
    t = (title or '').strip()
    if not t or not AC_RE.search(t):
        return False
    if ACC_RE.search(t) or ACC_EXTRA_RE.search(t) or excluded_offer(t):
        return False
    return model_in_title(t, model_norm)


OBSERVATION_RECOVERY_FILE = 'price_recovery.json'
OBSERVATION_RECOVERY_KIND = 'private-observation-recovery-v1'
RETIRED_RECOVERY_MARKER = {
    'schemaVersion': 1,
    'kind': OBSERVATION_RECOVERY_KIND,
    'retired': True,
}
_RECOVERY_DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def _recovery_hkt_today():
    return (datetime.datetime.now(datetime.timezone.utc)
            + datetime.timedelta(hours=8)).date()


def _recovery_sha256_json(obj):
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True,
                     separators=(',', ':')).encode('utf-8')
    return 'sha256:' + hashlib.sha256(raw).hexdigest()


def is_retired_price_recovery(data):
    """True only for the exact retired marker written when clearing an overlay."""
    return isinstance(data, dict) and data == RETIRED_RECOVERY_MARKER


def validate_price_recovery(data, *, today=None, allow_retired=True, allow_expired=False):
    """Validate a private observation-recovery overlay (fail-closed).

    Returns `{}` only when `allow_retired` matches `RETIRED_RECOVERY_MARKER`
    or when `allow_expired` matches an otherwise valid expired overlay.
    """
    if allow_retired and is_retired_price_recovery(data):
        return {}
    if (not isinstance(data, dict)
            or data.get('schemaVersion') != 1
            or data.get('kind') != OBSERVATION_RECOVERY_KIND
            or data.get('notOfficialBatch') is not True
            or not isinstance(data.get('prices'), dict)
            or not data['prices']
            or not isinstance(data.get('reinstated'), list)):
        raise ValueError('invalid price recovery overlay')
    source_rev = data.get('sourceRevision')
    if (not isinstance(source_rev, str)
            or not re.fullmatch(r'[0-9a-f]{40}', source_rev)):
        raise ValueError('invalid price recovery source revision')
    dates = {}
    for field in ('observedFrom', 'observedTo', 'validFrom', 'validUntil'):
        value = data.get(field)
        if not isinstance(value, str) or not _RECOVERY_DATE_RE.fullmatch(value):
            raise ValueError('invalid price recovery dates')
        try:
            dates[field] = datetime.date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError('invalid price recovery dates') from exc
    if not (dates['validFrom'] <= dates['observedFrom'] <= dates['observedTo']
            <= dates['validUntil']):
        raise ValueError('invalid price recovery dates')
    check_day = _recovery_hkt_today() if today is None else today
    expired = dates['validUntil'] < check_day
    if expired and not allow_expired:
        raise ValueError('expired price recovery overlay')
    prices = data['prices']
    if data.get('pricesSnapshotHash') != _recovery_sha256_json(prices):
        raise ValueError('price recovery integrity mismatch')
    unit_offers = installed_offers = accepted_rows = 0
    for model, entry in prices.items():
        if not isinstance(model, str) or not model or not isinstance(entry, dict):
            raise ValueError('invalid price recovery entry')
        if (not isinstance(entry.get('quotes'), list) or not entry['quotes']
                or verified_price(entry, model) != entry.get('price')):
            raise ValueError('invalid price recovery entry')
        updated = entry.get('updated')
        if (not isinstance(updated, str) or not _RECOVERY_DATE_RE.fullmatch(updated)
                or not (data['observedFrom'] <= updated <= data['observedTo'])):
            raise ValueError('invalid price recovery entry date')
        for quote in entry['quotes']:
            if not isinstance(quote, dict):
                raise ValueError('invalid price recovery quote')
            amount = raw_amount(quote.get('amount'))
            if amount is None or amount < MIN_QUOTE or int(amount) != amount:
                raise ValueError('invalid price recovery quote')
            title = quote.get('matchedTitle')
            source = str(quote.get('nindex') or '')
            if not new_unit(title, model, quote):
                raise ValueError('non-compliant price recovery quote')
            if RESALE.search(source + ' ' + str(title or '')):
                raise ValueError('non-compliant price recovery quote')
        unit = verified_amounts(entry, model, installed=False)
        fitted = verified_amounts(entry, model, installed=True)
        if not unit and not fitted:
            raise ValueError('price recovery entry has no verified offers')
        unit_offers += len(unit)
        installed_offers += len(fitted)
        accepted_rows += len(entry['quotes'])
    if (data.get('modelCount') != len(prices)
            or data.get('offerCount') != unit_offers + installed_offers
            or data.get('acceptedProductRows') != accepted_rows
            or data.get('notOfficialBatch') is not True):
        raise ValueError('price recovery count mismatch')
    seen_keys, seen_models = set(), set()
    for item in data['reinstated']:
        if not isinstance(item, dict):
            raise ValueError('invalid price recovery reinstatement')
        key, model = item.get('key'), item.get('model')
        if (not isinstance(key, str) or '|' not in key
                or not isinstance(model, str) or model not in prices
                or key in seen_keys or model in seen_models):
            raise ValueError('invalid price recovery reinstatement')
        seen_keys.add(key)
        seen_models.add(model)
    if expired:
        return {}
    return data
