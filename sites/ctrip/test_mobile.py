"""Regression checks against a fresh copy of the Ctrip site database."""
from contextlib import closing
from pathlib import Path
import runpy
import shutil

import pytest

import app as site


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(site, 'DB', tmp_path / 'test.db')
    shutil.copyfile(site.SEED, site.DB)
    monkeypatch.setitem(site.app.config, 'TESTING', True)
    return site.app.test_client()


def test_mobile_entries(client):
    gate = runpy.run_path(str(Path(__file__).resolve().parents[2] / 'tools/coupled-pipeline/anti_laziness_gate.py'))
    html = {url: client.get(url).get_data(as_text=True) for url in ['/m', '/m/my']}
    for check in ('check_no_dead_or_collapsed_entry', 'check_no_meta_leak'):
        assert gate[check](html)['findings'] == []
    assert not (site.BASE / 'templates/mobile_subpage.html').exists()
    for path in ('ai-planner wallet service favorites history points coupons passengers vouchers '
                 'gift-cards checklist cart settings profile elder-card vip orders/CT260001 scan '
                 'footprints refunds map guides community/tasks community/new community/creator community/topics '
                 'community/hot finance/business finance/credit finance/naquhua finance/bank-offers').split():
        response = client.get('/m/' + path)
        assert response.status_code == 200, path
        assert 'm-back-btn' in response.text, path


def test_mobile_passenger_and_family(client):
    fields = dict(name='测试乘客', id_type='护照', id_number='TEST56789', phone='13800000000')
    assert client.post('/m/passengers', data=fields).status_code == 302
    assert '测试乘客' in client.get('/m/passengers').text
    with closing(site.connect()) as db:
        pid = db.execute('SELECT id FROM frequent_passengers WHERE name=?', (fields['name'],)).fetchone()[0]
    client.post('/m/elder-card', data={'id':pid})
    assert '拨打电话' in client.get('/m/elder-card').text
    client.post('/m/passengers', data={'delete':pid})
    assert '测试乘客' not in client.get('/m/passengers').text
    assert '拨打电话' not in client.get('/m/elder-card').text


def test_mobile_persistence(client):
    for count in [1, 0]:
        client.post('/m/checklist', data={'toggle':'身份证或护照'})
        assert f'已完成 {count} /' in client.get('/m/checklist').text
    client.post('/m/coupons', data={'code':'CTRIP50'})
    client.post('/m/coupons', data={'code':'CTRIP50'})
    assert client.get('/m/coupons').text.count('会员酒店立减券') == 1
    assert '6 张优惠券' in client.get('/m/vip').text
    client.get('/m/hotels/6245432')
    assert '/m/hotels/6245432' in client.get('/m/history').text
    client.post('/m/cart', data={'add':6245432})
    assert '/m/hotels/6245432' in client.get('/m/cart').text
    client.post('/m/cart', data={'remove':6245432})
    assert '/m/hotels/6245432' not in client.get('/m/cart').text
