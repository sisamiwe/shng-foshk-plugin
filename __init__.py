#!/usr/bin/env python3
# vim: set encoding=utf-8 tabstop=4 softtabstop=4 shiftwidth=4 expandtab
#########################################################################
#  Copyright 2022-      Michael Wenzel              wenzel_michael@web.de
#########################################################################
#  This file is part of SmartHomeNG.
#  https://www.smarthomeNG.de
#  https://knx-user-forum.de/forum/supportforen/smarthome-py
#
#  Plugin to connect to Foshk / Ecowitt Weather Gateway.
#
#  SmartHomeNG is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  SmartHomeNG is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with SmartHomeNG. If not, see <http://www.gnu.org/licenses/>.
#
#########################################################################


# API: https://osswww.ecowitt.net/uploads/20220407/WN1900%20GW1000,1100%20WH2680,2650%20telenet%20v1.6.4.pdf

import os
import threading
import pickle

from lib.model.smartplugin import SmartPlugin
from lib.utils import Utils
from lib.shtime import Shtime
from .webif import WebInterface

from .config import DebugLogConfig, GatewayConfig
from .datapoints import DataPoints
from .exceptions import GatewayConnectError, GatewayIOError, UnknownApiCommand
from .gateway_driver import GatewayDriver
from .utility import is_port_valid

# seconds between the attempts to connect to the gateway
CONNECT_CYCLE = 60


class Foshk(SmartPlugin):
    """Main class of the Plugin. Does all plugin specific stuff and provides the update functions for the items."""

    PLUGIN_VERSION = '2.0.0'
    ALLOW_MULTIINSTANCE = True

    def __init__(self, sh=None, **kwargs):
        """Initializes the plugin"""

        # call init code of parent class (SmartPlugin)
        super().__init__()

        # define variables and attributes
        self._data_lock = threading.RLock()  # serialises processing of received data
        self.data_dict = dict()  # dict to hold all live data gotten from weather station gateway via post, api and http
        self.gateway: GatewayDriver | None = None  # driver object, None until the gateway answered for the first time
        self._connect_lock = threading.Lock()  # only one attempt to connect at a time
        self._outage_reported = False
        self.alive = False  # plugin alive
        self.pickle_filepath = os.path.join(self.get_sh().get_vardir(), 'plugin_data', self.get_fullname())
        self.shtime = Shtime.get_instance()

        # get the parameters for the plugin (as defined in metadata plugin.yaml):
        gateway_address = self.get_parameter_value('Gateway_IP')
        if gateway_address in ['127.0.0.1', '0.0.0.0']:
            gateway_address = None

        gateway_port = self.get_parameter_value('Gateway_Port')
        if gateway_port == 0 or not is_port_valid(gateway_port):
            gateway_port = None

        api_update_cycle = self.get_parameter_value('Gateway_Poll_Cycle')
        if api_update_cycle == 0:
            api_update_cycle = None

        api_update_crontab = self.get_parameter_value('Gateway_Poll_Cycle_Crontab')
        if not api_update_crontab:
            api_update_crontab = None
        if not (api_update_cycle or api_update_crontab):
            self.logger.warning(
                f'{self.get_fullname()}: no update cycle or crontab set. The data will not be polled automatically'
            )

        fw_check_crontab = self.get_parameter_value('FW_Update_Check_Crontab')
        if not fw_check_crontab:
            fw_check_crontab = None

        _ecowitt_data_cycle = self.get_parameter_value('Ecowitt_Data_Cycle')

        gateway_config = {
            'ip_address': gateway_address,
            'port': gateway_port,
            'api_data_cycle': api_update_cycle,
            'api_data_crontab': api_update_crontab,
            'fw_check_crontab': fw_check_crontab,
            'use_wh32': self.get_parameter_value('Use_of_WH32'),
            'ignore_wh40_batt': self.get_parameter_value('Ignore_WH40_Battery'),
            'discovery_method': self.get_parameter_value('Discovery_Method'),
            'lang': self.get_sh().get_defaultlanguage(),
            'post_server_cycle': max(_ecowitt_data_cycle, 16) if _ecowitt_data_cycle else 0,
        }

        # init Config Classes
        self.gw_config = GatewayConfig(**gateway_config)

        self.init_webinterface(WebInterface)

    def run(self):
        """Run method for the plugin"""

        self.logger.debug('Run method called')

        self.alive = True

        # the gateway may be slow or missing, so do not wait for it here
        self.scheduler_add('connect', self._connect, cycle=CONNECT_CYCLE, offset=0)

        # let the plugin change the state of pause_item
        if self._pause_item:
            self._pause_item(False, self.get_fullname())

    def stop(self):
        """Stop method for the plugin"""

        with self._data_lock:
            self.alive = False
            self.scheduler_remove_all()
            gateway = self.gateway
        if gateway is not None:
            gateway.stop()
            gateway.save_all_relevant_data()

    def _connect(self) -> None:
        """
        Connect to the gateway and start polling

        Called cyclically until the gateway answers.
        """

        if not self._connect_lock.acquire(blocking=False):
            return  # the previous attempt is still waiting for an answer
        try:
            if self.alive:
                self._try_connect()
        finally:
            self._connect_lock.release()

    def _try_connect(self) -> None:
        """Do one attempt to connect to the gateway, an outage is reported only once"""

        configured_address = self.gw_config.ip_address, self.gw_config.port
        try:
            gateway = self.gateway or GatewayDriver(plugin_instance=self)
            meta_data = self._read_gateway_meta_data(gateway)
            self._start_upload(gateway)
        except (GatewayConnectError, GatewayIOError) as e:
            if self.gateway is None:
                # forget a discovered address, the next attempt has to search again
                self.gw_config.ip_address, self.gw_config.port = configured_address
            if self._outage_reported:
                self.logger.debug(f'Gateway still not reachable: {e}')
            else:
                self._outage_reported = True
                self.logger.warning(
                    f'Gateway {configured_address[0] or ""} not reachable, trying again every {CONNECT_CYCLE} s: {e}'
                )
            return

        with self._data_lock:
            if not self.alive:
                # stopped in the meantime
                gateway.stop()
                return
            self.gateway = gateway
            self.scheduler_remove('connect')
            self._add_poll_schedulers(gateway)

        self._outage_reported = False
        self.logger.info(f'Connected to {gateway.gateway_model} at {gateway.ip_address}:{gateway.port}')
        self.process_data('api', meta_data)

    def _start_upload(self, gateway: GatewayDriver) -> None:
        """Let the gateway upload its data, if this is configured"""

        try:
            gateway.run()
        except UnknownApiCommand as e:
            self.logger.warning(f'The gateway does not support the upload of data: {e}')

    def _add_poll_schedulers(self, gateway: GatewayDriver) -> None:
        """Add the jobs which request data from the gateway"""

        cycle, cron = self.gw_config.api_data_cycle, self.gw_config.api_data_crontab
        self.scheduler_add('poll_api', gateway.get_current_api_data, cycle=cycle, cron=cron)

        if self.gw_config.fw_check_crontab is not None:
            self.scheduler_add(
                'check_fw_update', self.is_firmware_update_available, cron=self.gw_config.fw_check_crontab
            )

        if gateway.http:
            self.scheduler_add('poll_http', self._poll_http, cycle=cycle, cron=cron)
        elif http_items := self.get_item_list(filter_key='source', filter_value='http'):
            paths = ', '.join(item.property.path for item in http_items)
            self.logger.warning(f'The gateway does not support http requests, these items get no values: {paths}')

    def parse_item(self, item):
        """
        Default plugin parse_item method. Is called when the plugin is initialized.

        The plugin can, corresponding to its attribute keywords, decide what to do with
        the item in future, like adding it to an internal array for future reference
        :param item:    The item to process.
        :return:        If the plugin needs to be informed of an items change you should return a call back function
                        like the function update_item down below. An example when this is needed is the knx plugin
                        where parse_item returns the update_item function when the attribute knx_send is found.
                        This means that when the items value is about to be updated, the call back function is called
                        with the item, caller, source and dest as arguments and in case of the knx plugin the value
                        can be sent to the knx with a knx write function within the knx plugin.
        """

        if self.has_iattr(item.conf, 'foshk_attribute'):
            foshk_attribute = (self.get_iattr_value(item.conf, 'foshk_attribute')).lower()

            # ignore item for showing fw_update_available, if FW-Update Check is not enabled.
            if foshk_attribute == DataPoints.FIRMWARE_UPDATE_AVAILABLE[0] and not self.gw_config.fw_check_crontab:
                self.logger.warning(
                    f' Item {item.path()} is configured to show {DataPoints.FIRMWARE_UPDATE_AVAILABLE[0]} but FW-Update Check not enabled. Item ignored'
                )
                return

            # define data_source
            if self.has_iattr(item.conf, 'foshk_datasource'):
                foshk_datasource = (self.get_iattr_value(item.conf, 'foshk_datasource')).lower()
                if foshk_datasource == 'post' and not self.gw_config.post_server_cycle:
                    self.logger.warning(
                        f" Item {item.path()} should use datasource {foshk_datasource} as per item.yaml, but 'ECOWITT'-protocol not enabled. Item ignored"
                    )
                    return

                source = foshk_datasource

            else:
                source = 'api'

            item_config_data_dict = {'foshk_attribute': foshk_attribute, 'source': source}
            self.add_item(item, config_data_dict=item_config_data_dict, mapping=f'{source}.{foshk_attribute}')

            if foshk_attribute.startswith('set') or foshk_attribute in (DataPoints.RESET[0], DataPoints.REBOOT[0]):
                return self.update_item

    def update_item(self, item, caller=None, source=None, dest=None):
        """
        Item has been updated

        This method is called, if the value of an item has been updated by SmartHomeNG.
        It should write the changed value out to the device (hardware/interface) that
        is managed by this plugin.

        :param item: item to be updated towards the plugin
        :param caller: if given it represents the callers name
        :param source: if given it represents the source
        :param dest: if given it represents the dest
        """

        if self.alive and caller != self.get_fullname():
            self.logger.info(f'Update item: {item.property.path}, item has been changed outside this plugin')

            if self.has_iattr(item.conf, 'foshk_attribute'):
                self.logger.debug(
                    f'update_item was called with item {item.property.path} from caller {caller}, source {source} and dest {dest}'
                )
                foshk_attribute = (self.get_iattr_value(item.conf, 'foshk_attribute')).lower()

                commands = {DataPoints.RESET[0]: self.reset, DataPoints.REBOOT[0]: self.reboot}
                # only True triggers, False must never reset or reboot the gateway
                if foshk_attribute in commands and item():
                    try:
                        result = commands[foshk_attribute]()
                    except GatewayIOError as e:
                        self.logger.error(f'{foshk_attribute} of gateway requested by {caller} failed: {e}')
                    else:
                        self.logger.info(f'{foshk_attribute} of gateway requested by {caller}: {result}')
                    item(False, self.get_fullname())

    #############################################################
    #  Data Collections and Update Methods
    #############################################################

    def _poll_http(self) -> None:
        """Poll live data via HTTP, if there are items using this data source"""

        if self.get_item_list(filter_key='source', filter_value='http'):
            self.gateway.get_current_http_data()

    @staticmethod
    def _read_gateway_meta_data(gateway: GatewayDriver) -> dict:
        """Read the meta information of the connected gateway"""

        return {
            DataPoints.MODEL[0]: gateway.gateway_model,
            DataPoints.FREQ[0]: gateway.api.get_system_params().get('frequency'),
            DataPoints.FIRMWARE[0]: gateway.firmware_version,
        }

    def process_data(self, source: str, data: dict) -> None:
        """
        Store received data and update the connected items

        Called by the threads which receive data, one packet is processed at a time.

        :param source: source the data come from
        :param data: received data
        """

        with self._data_lock:
            if not self.alive:
                return
            if DebugLogConfig.main_class:
                self.logger.debug(f'{source=}, {data=}')
            self._update_data_dict(data=data, source=source)
            self._update_item_values(data=data, source=source)

    def _update_item_values(self, data: dict, source: str) -> None:
        """
        Updates the value of connected items

        :param data: data to be used for update
        :param source: source the data come from
        """

        self.logger.debug(f'Called with {source=}')

        for foshk_attribute in data:
            item_list = self.get_items_for_mapping(f'{source}.{foshk_attribute}')

            if DebugLogConfig.main_class:
                self.logger.debug(f'Working {foshk_attribute=}')

            if not item_list:
                if DebugLogConfig.main_class:
                    self.logger.debug(
                        f'No item found for foshk_attribute={foshk_attribute!r} at datasource={source!r} has been found.'
                    )
                continue

            if DebugLogConfig.main_class:
                self.logger.debug(f'Got corresponding items: {item_list=}')

            for item in item_list:
                value = data[foshk_attribute]
                if DebugLogConfig.main_class:
                    self.logger.debug(f'Item={item.path()} with {foshk_attribute=}, {source=} will be set to {value=}')
                # update plg_item_dict
                item_config = self.get_item_config(item)
                item_config.update({'value': value})
                # update item value
                item(value, self.get_fullname(), source)

        if DebugLogConfig.main_class:
            self.logger.debug('Updating item values finished')

    def _update_data_dict(self, data: dict, source: str):
        """Updates the plugin internal data dicts"""

        self.logger.debug(f"Called with source='{source}'")

        for entry in data:
            if entry not in self.data_dict:
                self.data_dict[entry] = {}

            self.data_dict[entry].update({source: data[entry]})

    #############################################################
    #  Config Methods
    #############################################################

    def save_pickle(self, filename: str, data) -> None:
        """Saves received data as pickle to given file"""

        # save pickle
        if data and len(data) > 0:
            self.logger.debug(f'Start writing data to {filename}')
            filename = f'{self.pickle_filepath}/{filename}.pkl'
            os.makedirs(os.path.dirname(filename), exist_ok=True)
            try:
                with open(filename, 'wb') as output:
                    try:
                        pickle.dump(data, output, pickle.HIGHEST_PROTOCOL)
                        self.logger.debug(f'Successfully wrote data to {filename}')
                    except Exception as e:
                        self.logger.debug(f'Unable to write data to {filename}: {e}')
                        pass
            except OSError as e:
                self.logger.debug(f'Unable to write data to {filename}: {e}')
                pass

    def read_pickle(self, filename: str):

        filename = f'{self.pickle_filepath}/{filename}.pkl'
        if os.path.exists(filename):
            with open(filename, 'rb') as data:
                try:
                    data = pickle.load(data)
                    self.logger.debug(f'Successfully read data from {filename}')
                    return data
                except Exception as e:
                    self.logger.debug(f'Unable to read data from {filename}: {e}')
                    return None

        self.logger.debug(f"Unable to read data from {filename}: 'File/Path not existing'")
        return None

    #############################################################
    #  Public Methods
    #############################################################

    def get_data_snapshot(self) -> dict:
        """Return a copy of the received data, safe to iterate while new data arrives"""

        with self._data_lock:
            return {key: dict(values) for key, values in self.data_dict.items()}

    def _connected_gateway(self) -> GatewayDriver:
        """
        Return the driver of the gateway

        :raises GatewayIOError: the gateway has not answered yet
        """

        if self.gateway is None:
            raise GatewayIOError('no connection to the gateway yet')
        return self.gateway

    def reboot(self):
        """Reboot device"""

        return self._connected_gateway().reboot()

    def reset(self):
        """Reset device"""

        return self._connected_gateway().reset()

    def is_firmware_update_available(self):
        """Check, if firmware update is available"""

        return self._connected_gateway().is_firmware_update_available()

    def update_firmware(self):
        """Run firmware update"""

        return self._connected_gateway().update_firmware()

    @property
    def gateway_model(self) -> str:
        return self._connected_gateway().gateway_model

    @property
    def firmware_version(self) -> str:
        return self._connected_gateway().firmware_version

    @property
    def system_parameters(self) -> dict:
        return self._connected_gateway().api.get_system_params()

    @property
    def log_level(self) -> int:
        return self.logger.getEffectiveLevel()
