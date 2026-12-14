"""Conservative, offline parsing. No requests or browser execution."""
import json
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse
from bs4 import BeautifulSoup


def walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk(child)


def kind(value):
    return str(value).rstrip('/').split('/')[-1].split(':')[-1].casefold()


def is_type(node, name):
    value = node.get('@type', [])
    return any(kind(t) == name for t in (value if isinstance(value, list) else [value]))


def safe_image(value):
    if isinstance(value, dict):
        value = value.get('url') or value.get('contentUrl')
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        p = urlparse(value)
        return value if p.scheme == 'https' and p.hostname and not p.username and not p.password else None
    except ValueError:
        return None


def money(value):
    try:
        n = Decimal(str(value))
        if n.is_finite() and n >= 0 and n <= Decimal('1000000000'):
            return str(n.quantize(Decimal('0.01')))
    except (InvalidOperation, ValueError, TypeError):
        pass
    return None


def short_text(value, limit=20000):
    return ' '.join(value.split())[:limit] if isinstance(value, str) and value.strip() else None


def inspect_html(html: str, listing_id=None, simulated=False):
    soup = BeautifulSoup(html, 'html.parser')
    meta = {}
    for tag in soup.find_all('meta'):
        key = tag.get('property') or tag.get('name')
        if isinstance(key, str) and tag.get('content'):
            meta.setdefault(key.casefold(), tag['content'])
    products, jsonld_count = [], 0
    for tag in soup.find_all('script', type='application/ld+json'):
        try:
            data = json.loads(tag.get_text())
            jsonld_count += 1
            products.extend(n for n in walk(data) if is_type(n, 'product'))
        except (ValueError, RecursionError):
            continue
    # Only trust a single distinct Product. Related listings can contaminate the page.
    product = products[0] if len(products) == 1 else {}
    offers = product.get('offers', [])
    if isinstance(offers, dict):
        offers = [offers]
    if not isinstance(offers, list):
        offers = []
    offers = [x for x in offers if isinstance(x, dict) and not is_type(x, 'aggregateoffer')]
    offer = offers[0] if len(offers) == 1 else {}
    provenance = {}

    def field(name, *candidates):
        for value, source in candidates:
            if value is not None and value != '' and value != []:
                provenance[name] = source
                return value
        return None

    title = field('title', (short_text(product.get('name'), 500), 'jsonld.product.name'),
                  (short_text(meta.get('og:title'), 500), 'og:title'))
    desc = field('description', (short_text(product.get('description')), 'jsonld.product.description'),
                 (short_text(meta.get('og:description')), 'og:description'),
                 (short_text(meta.get('description')), 'meta.description'))
    images_raw = product.get('image', [])
    if not isinstance(images_raw, list):
        images_raw = [images_raw]
    images = list(dict.fromkeys(i for i in map(safe_image, images_raw) if i))[:30]
    if images:
        provenance['images'] = 'jsonld.product.image'
    elif safe_image(meta.get('og:image')):
        images = [safe_image(meta['og:image'])]
        provenance['images'] = 'og:image'
    price = field('price.amount', (money(offer.get('price')), 'jsonld.offer.price'),
                  (money(meta.get('product:price:amount')), 'og.product:price:amount'))
    currency_raw = offer.get('priceCurrency') or meta.get('product:price:currency')
    currency = str(currency_raw).upper() if currency_raw and re.fullmatch(r'[A-Za-z]{3}', str(currency_raw)) else None
    if currency:
        provenance['price.currency'] = 'jsonld.offer.priceCurrency' if offer.get('priceCurrency') else 'og.product:price:currency'
    schema_state = kind(offer.get('availability', ''))
    # Only visible text, not scripts/styles. Ignore related products by requiring explicit signals.
    for tag in soup(['script', 'style', 'template', 'noscript', 'head']):
        tag.decompose()
    visible = ' '.join(soup.stripped_strings).casefold()
    buttons = [' '.join(t.stripped_strings).casefold() for t in soup.select('button, [role="button"], a')]
    fixed = any(x.strip() == 'buy it now' for x in buttons)
    auction = any(x.strip() in {'place bid', 'bid now'} for x in buttons)
    sold = any(x in visible for x in ('this item has been sold', 'this listing was sold', 'this listing has sold'))
    ended = any(x in visible for x in ('this listing has ended', 'this listing was ended'))
    blocked = any(x in visible for x in ('verify you are human', 'verify that you are human', 'access denied', 'security challenge', 'pardon our interruption', 'checking your browser', 'captcha'))
    login = any(x in visible for x in ('sign in to continue', 'please sign in to view', 'sign in to view this listing'))
    evidence = []
    for condition, name in [(fixed,'VISIBLE_BUY_IT_NOW'), (auction,'VISIBLE_BID'), (sold,'VISIBLE_SOLD'), (ended,'VISIBLE_ENDED'), (blocked,'CHALLENGE_TEXT'), (login,'LOGIN_TEXT')]:
        if condition:
            evidence.append(name)
    if schema_state:
        evidence.append('JSONLD_AVAILABILITY:' + schema_state)
    if len(products) != 1:
        evidence.append('PRODUCT_NODE_COUNT:' + str(len(products)))
    status = 'UNKNOWN'
    in_stock = schema_state in {'instock', 'limitedavailability'}
    unavailable = schema_state in {'outofstock', 'soldout', 'discontinued'}
    if blocked:
        status = 'ACCESS_DENIED'
    elif login:
        status = 'LOGIN_REQUIRED'
    elif (in_stock or fixed) and (sold or ended or unavailable):
        status = 'UNKNOWN'  # contradictory signals, never publish
        evidence.append('CONFLICTING_AVAILABILITY')
    elif sold or schema_state == 'soldout':
        status = 'SOLD'
    elif ended:
        status = 'ENDED'
    elif unavailable:
        status = 'OUT_OF_STOCK'
    elif auction and not fixed:
        status = 'AUCTION'
    elif in_stock and fixed and not auction and len(products) == 1 and len(offers) == 1 and title and price is not None and currency:
        status = 'AVAILABLE'
    # Optional structured values are observations, not independently verified facts.
    inventory = offer.get('inventoryLevel')
    raw_quantity = inventory.get('value') if isinstance(inventory, dict) else None
    quantity = None
    if not isinstance(raw_quantity, bool) and re.fullmatch(r'[0-9]{1,6}', str(raw_quantity)):
        quantity = int(raw_quantity)
        provenance['availability.quantity'] = 'jsonld.offer.inventoryLevel.value'
        if quantity == 0 and status == 'AVAILABLE':
            status = 'UNKNOWN'
            evidence.append('CONFLICTING_INVENTORY')
    numismatics = {'year':None, 'country':None, 'material':None, 'grade':None, 'certification':None}
    property_names = {'year':'year','country':'country','country of origin':'country','material':'material',
                      'grade':'grade','certification':'certification','mint':'mint','denomination':'denomination'}
    properties = product.get('additionalProperty', [])
    if isinstance(properties, dict): properties = [properties]
    if isinstance(properties, list):
        for prop in properties:
            if not isinstance(prop, dict): continue
            name = property_names.get(str(prop.get('name','')).strip().casefold())
            value = prop.get('value')
            if name and isinstance(value, (str, int)) and not isinstance(value, bool):
                numismatics[name] = short_text(str(value), 200)
                provenance['numismatics.'+name] = 'jsonld.product.additionalProperty'
    if not numismatics['material'] and short_text(product.get('material'), 200):
        numismatics['material'] = short_text(product['material'], 200)
        provenance['numismatics.material'] = 'jsonld.product.material'
    # A parser cannot verify checkout eligibility or full seller description.
    purchase_type = 'buy_it_now' if fixed and not auction else 'auction' if auction and not fixed else None
    record = {
        'listing_id': listing_id, 'title': title, 'description': desc,
        'description_complete': None, 'images': images,
        'price': {'amount': price, 'currency': currency},
        'availability': {'status': status, 'quantity': quantity, 'purchase_type': purchase_type,
                         'eligible_to_purchase': None},
        'shipping': {'destination': 'US-NY', 'cost': None, 'eligible': None, 'estimated_delivery': None},
        'numismatics': numismatics,
        'diagnostics': {'jsonld_documents': jsonld_count, 'product_nodes': len(products),
                        'offer_nodes': len(offers), 'evidence': evidence, 'provenance': provenance},
        'simulated': simulated,
    }
    required = {'title': title, 'description': desc, 'images': images, 'price.amount': price,
                'price.currency': currency, 'availability.status': status if status not in {'UNKNOWN','LOGIN_REQUIRED','ACCESS_DENIED'} else None,
                'availability.purchase_type': purchase_type, 'shipping.cost': None, 'shipping.eligible': None,
                'availability.quantity': quantity, 'description_complete': None}
    missing = [k for k, v in required.items() if v is None or v == []]
    record['diagnostics']['missing_fields'] = missing
    record['diagnostics']['coverage_pct'] = round(100 * (len(required)-len(missing))/len(required), 1)
    return record
