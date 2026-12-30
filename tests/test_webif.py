import json
import logging
import os
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

import cherrypy
import pytest

from plugins.priv_foshk.exceptions import GatewayIOError
from plugins.priv_foshk.webif import WebInterface

ROOT = Path(__file__).parents[3]
HOSTILE = '<script>alert(1)</script>'


@pytest.fixture
def webif(monkeypatch):
    monkeypatch.setattr('lib.model.smartplugin.Modules', MagicMock())
    # the translation needs a running core
    monkeypatch.setattr(WebInterface, 'translate', lambda self, txt, vars=None: txt)
    plugin = MagicMock()
    plugin.logger = logging.getLogger('test_foshk')
    plugin.path_join = os.path.join
    plugin.mod_http.gtemplates_dir = str(ROOT / 'modules' / 'http' / 'webif' / 'gtemplates')
    plugin.mod_http.gstatic_dir = str(ROOT / 'modules' / 'http' / 'webif' / 'gstatic')
    plugin._add_translation = False
    plugin.get_shortname.return_value = 'foshk'
    plugin.get_parameter_value.return_value = 100
    plugin.log_level = 10

    item = MagicMock(return_value=HOSTILE)
    item.property.path = 'weather.outtemp'
    item.property.type = 'str'
    item.property.last_update = item.property.last_change = datetime(2026, 12, 22, 10)
    plugin.get_item_list.return_value = [item]
    plugin.get_item_config.return_value = {'foshk_attribute': 'outtemp', 'source': 'api'}
    plugin.get_data_snapshot.return_value = {'outtemp': {'api': HOSTILE}}

    api = plugin.gateway.api
    api.device_list = [{'model': 'WH2650', 'mac': '00:00', 'ip_address': '192.0.2.1', 'ssid': HOSTILE}]
    api.sensors.get_connected_addresses.return_value = [b'\x00']
    api.get_system_params.return_value = {'frequency': '868 MHz'}
    api.get_custom_params.return_value = {'server': '192.0.2.2', 'password': 'topsecret'}
    api.get_calibration_coefficient.return_value = {'uv': 1.0}
    api.get_offset_calibration.return_value = {'intemp': 0.0}
    api.get_mulch_offset.return_value = {0: {'temp': 0.0, 'humid': 1}}
    api.get_soil_calibration.return_value = {0: {'ad': 200}}
    api.get_pm25_offset.return_value = {0: 0.0}
    api.get_co2_offset.return_value = {'co2': 0}

    return WebInterface(str(Path(__file__).parents[1] / 'webif'), plugin)


def test_page_escapes_received_data_and_hides_the_password(webif):
    page = webif.index()

    assert HOSTILE not in page
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in page
    assert 'topsecret' not in page
    assert 'id="weather.outtemp_value"' in page
    assert 'id="data_outtemp_api"' in page
    assert webif._csrf_token in page


def test_page_is_shown_if_the_gateway_stops_answering(webif):
    webif.plugin.gateway.api.get_system_params.side_effect = GatewayIOError('no answer')

    page = webif.index()

    assert 'no answer' in page
    webif.plugin.gateway.api.get_custom_params.assert_not_called()


def test_page_is_shown_before_the_gateway_answered(webif):
    webif.plugin.gateway = None

    assert 'Das Gateway hat noch nicht geantwortet.' in webif.index()


def test_update_data_contains_items_and_received_data(webif):
    data = json.loads(webif.get_data_html('live'))

    assert data['items']['weather.outtemp']['value'] == HOSTILE
    assert data['data'] == {'outtemp': {'api': HOSTILE}}


@pytest.mark.parametrize('method, token, status', [('GET', None, 405), ('POST', 'wrong', 403), ('POST', 'ä', 403)])
def test_command_is_rejected_without_post_and_token(webif, monkeypatch, method, token, status):
    monkeypatch.setattr(cherrypy.request, 'method', method, raising=False)

    with pytest.raises(cherrypy.HTTPError) as error:
        webif.command('reset', token or webif._csrf_token)

    assert error.value.status == status
    webif.plugin.reset.assert_not_called()


def test_command_from_the_page_is_executed_and_redirects(webif, monkeypatch):
    monkeypatch.setattr(cherrypy.request, 'method', 'POST', raising=False)
    webif.plugin.reboot.return_value = 'SUCCESS'

    with pytest.raises(cherrypy.HTTPRedirect) as redirect:
        webif.command('reboot', webif._csrf_token)

    webif.plugin.reboot.assert_called_once_with()
    assert redirect.value.urls[0].endswith('index?action=reboot&result=SUCCESS')
