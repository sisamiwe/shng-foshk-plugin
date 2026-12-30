import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from plugins.priv_foshk import Foshk
from plugins.priv_foshk.config import GatewayConfig
from plugins.priv_foshk.exceptions import GatewayIOError
from plugins.priv_foshk.gateway_api import ApiParser
from plugins.priv_foshk.gateway_device import GatewayDevice
from plugins.priv_foshk.gateway_driver import GatewayDriver
from plugins.priv_foshk.gateway_http import HttpParser
from plugins.priv_foshk.gateway_tcp import GatewayTcp, TcpParser
from plugins.priv_foshk.utility import ver_str_to_num


@pytest.fixture
def plugin():
    gw_config = GatewayConfig()
    return SimpleNamespace(logger=logging.getLogger('test_foshk'), gw_config=gw_config)


@pytest.fixture
def device(plugin):
    device = GatewayDevice.__new__(GatewayDevice)
    device.logger = plugin.logger
    device.battery_warning = None
    device.leakage_warning = False
    device.sensors_all = []
    device.sensors_missed = {}
    return device


def test_initialisation_does_not_contact_the_gateway(monkeypatch):
    connect = MagicMock()
    monkeypatch.setattr('plugins.priv_foshk.GatewayDriver', connect)
    monkeypatch.setattr('plugins.priv_foshk.Shtime', MagicMock())
    parameters = {'Gateway_IP': '192.0.2.1', 'Gateway_Port': 45000, 'Gateway_Poll_Cycle': 20, 'Ecowitt_Data_Cycle': 0}
    monkeypatch.setattr(Foshk, 'get_parameter_value', lambda self, name: parameters.get(name), raising=False)
    monkeypatch.setattr(Foshk, 'get_fullname', lambda self: 'foshk')
    monkeypatch.setattr(Foshk, 'get_sh', lambda self: MagicMock(**{'get_vardir.return_value': 'var'}))
    monkeypatch.setattr(Foshk, 'init_webinterface', MagicMock())
    monkeypatch.setattr(Foshk, 'logger', logging.getLogger('test_foshk'), raising=False)

    assert Foshk().gateway is None
    connect.assert_not_called()


@pytest.mark.parametrize('state, critical', [('OK', False), ('DC', False), (None, False), ('low', True)])
def test_only_weak_batteries_raise_the_warning(device, state, critical):
    data = {}
    device.check_battery(data, {'wh41_ch1': state})
    assert data['battery_warning'] is critical


def test_sensor_is_only_lost_after_consecutive_cycles(device):
    data = {}
    for connected in ([b'a'], [], [b'a'], []):
        device.check_sensors(data, connected)
    assert data['sensor_warning'] is False

    device.check_sensors(data, [])
    assert data['sensor_warning'] is True


def test_leakage_warning_is_a_bool(device):
    assert device.get_leakage_warning({}) is False
    assert device.get_leakage_warning({'leak1': True, 'leak2': True}) is True
    assert device.get_leakage_warning({}) is False


def test_wh46_data_is_decoded(plugin):
    parser = ApiParser(plugin)
    data = parser.parse_addressed_data(b'\x6b' + bytes(24), parser.api_data_struct)
    assert data['pm4'] == 0


def test_http_piezo_rain_does_not_overwrite_the_rain_gauge(plugin):
    data = HttpParser(plugin).parse_livedata(
        {'rain': [{'id': '0x10', 'val': '1.0 mm'}], 'piezoRain': [{'id': '0x10', 'val': '2.0 mm', 'battery': '5'}]}
    )
    assert (data['rain_day'], data['p_rain_day'], data['ws90_batt']) == (1, 2, 5)


def test_http_channel_battery_has_the_key_of_the_sensor(plugin):
    data = HttpParser(plugin).parse_livedata({'ch_soil': [{'channel': '2', 'humidity': '30%', 'battery': '4'}]})
    assert data['wh51_ch2_batt'] == 4


def test_unchanged_custom_server_settings_are_not_written(plugin):
    driver = GatewayDriver.__new__(GatewayDriver)
    driver.logger, driver.gw_config, driver.api = plugin.logger, plugin.gw_config, MagicMock()
    driver.api.get_custom_params.return_value = {
        'id': '',
        'password': '',
        'server': '192.0.2.2',
        'port': 8081,
        'interval': 20,
        'type': 0,
        'active': 1,
    }

    assert driver.set_custom_params(custom_host='192.0.2.2', custom_port=8081, custom_interval=20) == 'NO NEED'
    driver.api.set_custom_params.assert_not_called()


def test_firmware_versions_are_compared_by_their_parts():
    assert ver_str_to_num('V1.7.10') < ver_str_to_num('V1.8.0')
    assert ver_str_to_num('GW2000A_V2.1.4') == (2, 1, 4)
    assert ver_str_to_num('unknown') is None


@pytest.fixture
def receiver(plugin):
    receiver = GatewayTcp.__new__(GatewayTcp)
    receiver.logger, receiver.parser, receiver.callback = plugin.logger, MagicMock(), MagicMock()
    return receiver


def test_request_without_data_is_ignored(receiver):
    receiver.handle_received_data(None, MagicMock(), 'POST /data/report/ HTTP/1.1\r\nHost: shng')
    receiver.callback.assert_not_called()


def test_error_while_processing_an_upload_is_reported(receiver, caplog):
    receiver.parser.parse_live_data.side_effect = ValueError('broken')
    receiver.handle_received_data(None, MagicMock(), 'POST / HTTP/1.1\r\n\r\nPASSKEY=abc&tempf=1')

    assert 'could not be processed' in caplog.text
    assert 'abc' not in caplog.text


def test_receiver_uses_the_next_free_port(receiver, monkeypatch):
    monkeypatch.setattr('plugins.priv_foshk.gateway_tcp.is_port_in_use', lambda port, host: port < 8082)
    assert receiver._select_port_for_tcp_server(8080, '192.0.2.2') == 8082

    monkeypatch.setattr('plugins.priv_foshk.gateway_tcp.is_port_in_use', lambda port, host: True)
    with pytest.raises(GatewayIOError):
        receiver._select_port_for_tcp_server(8080, '192.0.2.2')


def test_lightning_is_counted_for_every_source_on_its_own(device):
    device.last_lightning = {}
    counts = []
    for source, total in (('api', 5), ('post', 5), ('api', 7), ('post', 8), ('api', 1)):
        data = {'lightningcount': total}
        device.calculate_lightning_count(data, source)
        counts.append(data.get('lightningcount'))

    # the first data of a source gives no number, a smaller total means the day has changed
    assert counts == [None, None, 2, 3, 1]


def test_thunderstorm_warning_follows_strikes_nearby(device, monkeypatch):
    now = [1000]
    monkeypatch.setattr('plugins.priv_foshk.gateway_device.time.time', lambda: now[0])
    device.thunderstorm_warning = False
    device.thunderstorm_last_strike = None

    assert not device.get_thunderstorm_warning({'lightningcount': 1, 'lightningdist': 31})
    assert not device.get_thunderstorm_warning({'lightningcount': 0, 'lightningdist': 10})
    assert device.get_thunderstorm_warning({'lightningcount': 1, 'lightningdist': 30})

    now[0] += 15 * 60 - 1
    assert device.get_thunderstorm_warning({})
    now[0] += 1
    assert not device.get_thunderstorm_warning({})


def test_uploaded_lightning_values_are_parsed(plugin):
    parser = TcpParser(plugin)

    data = parser.parse_live_data('dateutc=2026-12-22+10:00:00&lightning_num=3&lightning=12&lightning_time=1', 'x')
    assert (data['lightningcount'], data['lightningdist']) == (3, 12)

    data = parser.parse_live_data('dateutc=2026-12-22+10:00:00&lightning_num=0&lightning=&lightning_time=', 'x')
    assert data['lightningcount'] == 0
    assert 'lightningdist' not in data and 'lightningdettime' not in data


def test_api_data_gets_the_solar_radiation_from_the_brightness():
    data = {'light': 4398.0, 'uv': 3.3}
    GatewayDevice.add_light_data(data)
    assert data == {'light': 4398.0, 'uv': 3.3, 'solarradiation': 34.7}

    data = {'solarradiation': 100}
    GatewayDevice.add_light_data(data)
    assert data['light'] == 12670


def test_sun_duration_is_calculated_from_the_solar_radiation_of_the_api(plugin):
    driver = GatewayDriver.__new__(GatewayDriver)
    driver.logger, driver.gw_config = plugin.logger, plugin.gw_config
    driver.gw_config.show_sensor_warning = driver.gw_config.show_battery_warning = False
    driver.gw_config.show_storm_warning = driver.gw_config.show_leakage_warning = False
    driver.rain_mapping_confirmed, driver.last_lightning = True, {}
    driver.thunderstorm_warning = False
    for name in ('calculate_rain', 'add_wind_avg', 'add_pressure_trend', 'add_temp_data', 'add_wind_data'):
        setattr(driver, name, MagicMock())
    seen = {}
    driver.add_sun_duration = lambda data: seen.update(data)

    driver._post_process_data({'light': 126700.0, 'uv': 3.3}, 'api')

    assert seen['solarradiation'] == 1000


def test_uploaded_solar_radiation_and_hourly_rain_keep_their_meaning(plugin):
    data = TcpParser(plugin).parse_live_data('dateutc=2026-12-22+10:00:00&solarradiation=34.7&hourlyrainin=0', 'x')
    assert data['solarradiation'] == 34.7
    assert data['rain_hour'] == 0
    assert 'uv' not in data
