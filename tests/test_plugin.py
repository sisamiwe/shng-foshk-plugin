import logging
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from ruamel.yaml import YAML

from plugins.priv_foshk import Foshk
from plugins.priv_foshk.exceptions import GatewayConnectError, GatewayIOError


@pytest.fixture
def plugin():
    # __init__ needs a gateway in the network, so only the needed attributes are set
    plugin = Foshk.__new__(Foshk)
    plugin.logger = logging.getLogger('test_foshk')
    plugin.alive = False
    plugin.data_dict = {}
    plugin.gateway = MagicMock()
    plugin.gw_config = MagicMock(fw_check_crontab=None)
    plugin._data_lock = threading.RLock()
    plugin._connect_lock = threading.Lock()
    plugin._outage_reported = False
    plugin._plg_item_dict = {}
    plugin._item_lookup_dict = {}
    plugin._pause_item = None
    plugin._pause_item_path = ''
    plugin.get_parameter_value = lambda name: ''
    plugin.get_fullname = lambda: 'foshk'
    plugin.scheduler_add = MagicMock()
    plugin.scheduler_remove = MagicMock()
    plugin.scheduler_remove_all = MagicMock()
    return plugin


def test_run_returns_and_can_be_resumed_after_pause(plugin):
    plugin.run()
    assert plugin.alive

    plugin.on_pause_item_change(True)
    assert not plugin.alive

    plugin.on_pause_item_change(False)
    assert plugin.alive


def scheduled(plugin):
    return [call.args[0] for call in plugin.scheduler_add.call_args_list]


def test_connection_is_retried_until_the_gateway_answers(plugin, monkeypatch, caplog):
    driver = MagicMock(gateway_model='WH2650', http=None)
    connect = MagicMock(side_effect=[GatewayConnectError('timeout'), GatewayConnectError('timeout'), driver])
    monkeypatch.setattr('plugins.priv_foshk.GatewayDriver', connect)
    plugin.gateway = None
    plugin.gw_config.ip_address = None

    plugin.run()
    connect.assert_not_called()
    assert scheduled(plugin) == ['connect']

    plugin._connect()
    plugin._connect()
    assert plugin.gateway is None
    assert scheduled(plugin) == ['connect']
    assert len([record for record in caplog.records if record.levelname == 'WARNING']) == 1

    plugin._connect()
    assert plugin.gateway is driver
    assert scheduled(plugin) == ['connect', 'poll_api']
    plugin.scheduler_remove.assert_called_once_with('connect')
    assert plugin.data_dict['model'] == {'api': 'WH2650'}


def test_discovered_address_is_forgotten_after_a_failed_attempt(plugin, monkeypatch):
    def connect(plugin_instance):
        plugin_instance.gw_config.ip_address = '192.0.2.7'
        raise GatewayConnectError('timeout')

    monkeypatch.setattr('plugins.priv_foshk.GatewayDriver', connect)
    plugin.gateway = None
    plugin.gw_config.ip_address = None
    plugin.run()
    plugin._connect()

    assert plugin.gw_config.ip_address is None


def test_stop_while_connecting_does_not_start_the_polling(plugin, monkeypatch):
    driver = MagicMock()

    def connect(plugin_instance):
        plugin_instance.stop()
        return driver

    monkeypatch.setattr('plugins.priv_foshk.GatewayDriver', connect)
    plugin.gateway = None
    plugin.run()
    plugin._connect()

    assert scheduled(plugin) == ['connect']
    driver.stop.assert_called_once_with()
    assert plugin.gateway is None


def test_only_one_attempt_to_connect_at_a_time(plugin, monkeypatch):
    connect = MagicMock()
    monkeypatch.setattr('plugins.priv_foshk.GatewayDriver', connect)
    plugin.gateway = None
    plugin.alive = True

    with plugin._connect_lock:
        plugin._connect()

    connect.assert_not_called()


def test_http_items_are_reported_if_the_gateway_has_no_http(plugin, caplog):
    item = MagicMock()
    item.property.path = 'weather.co2'
    plugin.add_item(item, config_data_dict={'source': 'http'}, mapping='http.co2')
    plugin.gateway.http = None
    plugin.run()
    plugin._connect()

    assert 'poll_http' not in scheduled(plugin)
    assert 'weather.co2' in caplog.text


def test_commands_fail_without_a_connection(plugin):
    plugin.gateway = None
    with pytest.raises(GatewayIOError):
        plugin.reboot()


def test_received_data_updates_the_mapped_item(plugin):
    item = MagicMock()
    item.property.path = 'weather.outtemp'
    plugin.add_item(item, config_data_dict={'source': 'api'}, mapping='api.outtemp')
    plugin.alive = True

    plugin.process_data('api', {'outtemp': 5.0})
    plugin.process_data('post', {'outtemp': 7.0})

    item.assert_called_once_with(5.0, 'foshk', 'api')


def test_received_data_is_ignored_while_stopped(plugin):
    plugin.process_data('api', {'outtemp': 5.0})
    assert plugin.data_dict == {}


def test_version_in_metadata_matches_class():
    metadata = YAML(typ='safe').load(Path(__file__).parents[1].joinpath('plugin.yaml').read_text(encoding='utf-8'))
    assert metadata['plugin']['version'] == Foshk.PLUGIN_VERSION


@pytest.mark.parametrize('command', ['reboot', 'reset'])
def test_item_set_to_true_triggers_the_gateway_command_once(plugin, command):
    item = MagicMock(conf={'foshk_attribute': command})
    item.property.path = f'weather.{command}'
    plugin.has_iattr = lambda conf, attr: attr in conf
    plugin.get_iattr_value = lambda conf, attr: conf[attr]
    update_item = plugin.parse_item(item)
    plugin.alive = True

    item.return_value = False
    update_item(item, 'admin')
    getattr(plugin.gateway, command).assert_not_called()

    item.return_value = True
    update_item(item, 'admin')
    getattr(plugin.gateway, command).assert_called_once_with()
    item.assert_called_with(False, 'foshk')
