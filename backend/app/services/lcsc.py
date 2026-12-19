from __future__ import annotations

from html.parser import HTMLParser

import httpx


class LcscError(Exception):
    pass


SEARCH_URL = 'https://lceda.cn/api/eda/product/search'
DETAIL_URL = 'https://wmsc.lcsc.com/ftps/wm/product/detail'
PDF_HOST = 'https://atta.szlcsc.com'


class _Description(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in ('br', 'p', 'div'):
            self.parts.append(' ')


def _read_json(client, url, params):
    try:
        response = client.get(url, params=params)
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _search_product(client, product_code):
    payload = _read_json(client, SEARCH_URL, {'keyword': product_code, 'page': 1, 'pageSize': 10})
    result = (payload or {}).get('result')
    items = result.get('productList') if isinstance(result, dict) else None
    if isinstance(items, list):
        for item in items:
            if isinstance(item, dict) and item.get('code') == product_code:
                return item
    return None


def _fields(payload):
    result = (payload or {}).get('result')
    rows = result.get('paramVOList') if isinstance(result, dict) else None
    fields = {}
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            key, value = row.get('paramName'), row.get('paramValue')
            if isinstance(key, str) and key.strip() and isinstance(value, (str, int, float)) and str(value).strip():
                fields[key.strip()] = str(value).strip()
    return fields


def fetch_lcsc(code: str, *, user_id: int | None = None) -> dict:
    code = (code or '').strip().upper()
    if not code:
        raise LcscError('查询失败，请手填')
    headers = {
        'Accept': 'application/json, text/plain, */*',
        'Referer': 'https://lceda.cn/',
        'Origin': 'https://lceda.cn',
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36',
    }
    with httpx.Client(timeout=15, follow_redirects=True, headers=headers) as client:
        item = _search_product(client, code)
        if not item:
            raise LcscError('查询失败，请手填')
        specs = _fields(_read_json(client, DETAIL_URL, {'productCode': code}))
    description = _Description()
    description.feed(str(item.get('highlightDesc') or ''))
    description.close()
    prices = item.get('priceList') or []
    price = prices[0].get('price') if prices and isinstance(prices[0], dict) else None
    try:
        unit_price = round(float(price), 6)
    except (ValueError, TypeError):
        unit_price = None
    image_url = ''
    if user_id is not None:
        from app.services.images import localize, safe_stem
        images = (_absolute_url(part) for part in str(item.get('image') or '').split('<$>'))
        remote = next(filter(None, images), '')
        if remote and safe_stem(code):
            image_url = localize(remote, f'lcsc-{safe_stem(code)}', user_id)
    return {
        'lcsc_code': code, 'mpn': item.get('model') or '', 'name': item.get('name') or '',
        'brand': item.get('brandName') or '', 'footprint': item.get('standard') or '',
        'category': (item.get('catalogName') or '').strip(),
        'params': ''.join(description.parts).strip(), 'specs': specs,
        'datasheet_url': _absolute_url(item.get('pdfFileUrl')), 'image_url': image_url,
        'mall_stock': _stock(item.get('stockNumber')),
        'mall_price': f'¥{price}' if unit_price is not None else '', 'unit_price': unit_price,
    }


def _absolute_url(value):
    text = str(value or '').strip()
    if text.startswith(('http://', 'https://')):
        return text
    if text.startswith('//'):
        return f'https:{text}'
    return f'{PDF_HOST}{text}' if text.startswith('/') else ''


def _stock(value):
    if isinstance(value, bool) or value is None or value == '':
        return None
    text = str(value).strip()
    return int(text) if text.isdecimal() else value
