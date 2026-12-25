import logging
from types import SimpleNamespace

import pytest

from plugins.priv_foshk.gateway_http import GatewayHttp
from plugins.priv_foshk.gateway_tcp import TcpParser


@pytest.fixture
def plugin():
    gw_config = SimpleNamespace(log_unknown_fields=False, ip_address='192.0.2.1', request_timeout=1)
    return SimpleNamespace(logger=logging.getLogger('test_foshk'), gw_config=gw_config)


def test_tcp_leak_channel_3_is_parsed(plugin):
    data = TcpParser(plugin).parse_live_data('dateutc=2026-12-22+10:00:00&leak_ch3=1', '192.0.2.2')
    assert data['leak3'] is True


def test_http_device_info_is_requested_from_device(plugin):
    response = {
        'rf_freq': '1',
        'sensorType': '1',
        'date': '2026-12-22T10:00',
        'tz_index': '39',
        'dst_stat': '0',
        'upgrade': '0',
        'apAuto': '1',
        'newVersion': '0',
        'apName': 'GW',
        'GW1100APpwd': '',
        'time': '20',
    }
    http = GatewayHttp(plugin)
    http.request = lambda cmd, **kwargs: response
    assert http.get_device_info()['frequency'] == '868 MHz'


def test_http_livedata_without_answer_is_empty(plugin):
    http = GatewayHttp(plugin)
    http.request = lambda cmd, **kwargs: None
    assert http.get_livedata() == {}
