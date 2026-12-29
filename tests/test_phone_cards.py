"""The driving log and the charge list on a phone, and the menu beside the tab bar.

A trip is a card: when and how far, the way with its two ends in one line each,
what it used and cost. What can be done with it opens with a tap. The menu at
the top does not repeat the tabs at the bottom.
"""
import re
from datetime import date, datetime, timedelta

import pytest

from services.geocode_service import place_parts
from services.i18n import format_weekday


@pytest.mark.parametrize('address,parts', [
    ('Main Street 12, 12345 Newtown', ('Main Street 12', 'Newtown')),
    ('12345 Newtown', ('Newtown', '')),
    ('Newtown, 12345 Newtown', ('Newtown', '')),
    ('Canal 1, 1012 AB Watertown', ('Canal 1', 'Watertown')),
    ('10 High St, SW1A 1AA Newtown', ('10 High St', 'Newtown')),
    ('Shop, 110 00 Newtown', ('Shop', 'Newtown')),
    ('Shop, Mall, 12345 Newtown, Country', ('Shop', 'Newtown')),
    ('Depot', ('Depot', '')), ('12345', ('12345', '')), ('', ('', '')), (None, ('', ''))])
def test_a_place_is_street_then_town_without_postcode(address, parts):
    assert place_parts(address) == parts


def test_the_day_carries_its_weekday_in_every_language():
    monday = date(2026, 12, 28)
    this_year = monday.year == date.today().year
    for lang, text in (('de', 'Mo., 28.12.'), ('en', 'Mon, 28 Dec'), ('fr', 'lun. 28/12'),
                       ('es', 'lun, 28/12'), ('it', 'lun 28/12'), ('nl', 'ma 28-12')):
        got = format_weekday(monday, lang)
        assert got == text if this_year else got.startswith(text)
    assert format_weekday('2019-01-01', 'de') == 'Di., 01.01.2019'      # another year is said
    assert format_weekday(None) == '' and format_weekday('soon') == 'soon'


@pytest.fixture
def web(fresh_app_modules, tmp_path):
    fresh_app_modules(('app', 'config', 'models', 'services'), EV_DATA_DIR=str(tmp_path), SECRET_KEY='phone-cards-test')
    from app import create_app
    app = create_app()
    app.config['TESTING'] = True
    with app.app_context():
        from models.database import AppConfig, ParkingEvent, Vehicle, db
        AppConfig.set('app_language', 'en')
        v = Vehicle.query.first() or Vehicle(name='Car')
        db.session.add(v)
        db.session.flush()
        t0 = datetime.now().replace(hour=8, minute=0, second=0, microsecond=0) - timedelta(days=3)
        for i, (label, address) in enumerate((('home', 'Main Street 1, 12345 Newtown'),
                                              ('other', 'Long Lane 99, 54321 Oldtown'), ('other', '54321 Oldtown'))):
            db.session.add(ParkingEvent(
                vehicle_id=v.id, arrived_at=t0 + timedelta(hours=3 * i), departed_at=t0 + timedelta(hours=3 * i + 2),
                lat=50.0 + i / 10, lon=10.0, label=label, address=address, soc_arrived=80 - 10 * i, soc_departed=80 - 10 * i,
                odometer_arrived=1000 + 20 * i, odometer_departed=1000 + 20 * i))
        db.session.commit()
    return app


def _trips(page):
    return re.findall(r'<tr data-from-id=.*?</tr>', page, re.S)


def _place(row, side):
    cell = re.search(r'<td class="small trip-endpoint t-%s".*?</td>' % side, row, re.S).group(0)
    return ' '.join(re.sub(r'<[^>]+>', '', cell).split())


def test_a_trip_names_its_ends_shortly_and_the_details_in_full(web):
    rows = _trips(web.test_client().get('/trips').get_data(as_text=True))
    assert len(rows) == 2
    newest, first = rows
    assert _place(first, 'from') == 'Home' and _place(first, 'to') == 'Long Lane 99, Oldtown'
    assert _place(newest, 'to') == 'Oldtown'
    for row in rows:
        more = re.search(r'<dl class="trip-more">.*?</dl>', row, re.S).group(0)
        assert '54321 Oldtown' in more                                   # nothing is lost
        assert row.count('class="trip-open"') == 1 and 'aria-expanded="false"' in row
        assert 'btn-edit-trip' in row and 'trip-split-btn' in row


def test_addresses_that_arrive_later_come_in_the_same_two_parts(web):
    c = web.test_client()
    with web.app_context():
        from models.database import ParkingEvent
        eid = ParkingEvent.query.filter_by(address='Long Lane 99, 54321 Oldtown').one().id
    d = c.post('/api/trips/parking_addresses', json={'ids': [eid]}).get_json()
    assert d['addresses'] == {str(eid): 'Long Lane 99, 54321 Oldtown'}
    assert d['parts'] == {str(eid): ['Long Lane 99', 'Oldtown']}


def test_the_menu_leaves_out_what_the_tab_bar_holds(web):
    page = web.test_client().get('/trips').get_data(as_text=True)
    nav = page[page.index('id="navbarNav"'):page.index('id="evTabbar"')]
    items = dict((h, 'ev-in-tabbar' in cls) for cls, h in re.findall(r'<li class="(nav-item[^"]*)">\s*<a class="nav-link[^"]*" href="([^"]+)"', nav))
    bar = page[page.index('id="evTabbar"'):]
    tabs = set(re.findall(r'<a href="([^"]+)"', bar[:bar.index('</nav>')]))
    assert {h for h, twice in items.items() if twice} == tabs == {'/', '/input', '/trips', '/report'}
    assert {h for h, twice in items.items() if not twice} == {'/pricing', '/maintenance', '/obd', '/logs', '/settings'}
    # one menu: the button at the top and "More" open the same element
    assert page.count('data-bs-target="#navbarNav"') == 2
    css = open('static/css/custom.css', encoding='utf-8').read()
    rule = css.index('.ev-in-tabbar { display: none; }')
    assert css.rindex('@media', 0, rule) == css.rindex('@media (max-width: 1199.98px)', 0, rule)


def test_signing_out_is_in_the_menu_only_with_a_sign_in(web):
    c = web.test_client()
    assert 'nav-logout' not in c.get('/trips').get_data(as_text=True)
    with web.app_context():
        from services import auth_service
        auth_service.set_credentials('someone', 'x' * 12)
    with c.session_transaction() as sess:
        sess['authed_user'] = 'someone'
    assert 'nav-logout' in c.get('/trips').get_data(as_text=True)
