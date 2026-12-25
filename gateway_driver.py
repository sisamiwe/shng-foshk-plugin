#!/usr/bin/env python3
# vim: set encoding=utf-8 tabstop=4 softtabstop=4 shiftwidth=4 expandtab
#########################################################################
#  Copyright 2022-      Michael Wenzel              wenzel_michael@web.de
#########################################################################
#  Based on the Ecowitt Gateway driver for WeeWX
#  https://github.com/weewx-contrib/weewx-gw1000
#  Copyright (C) 2020-2024 Gary Roderick, GNU General Public License v3 or later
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

from configparser import ConfigParser

import requests
import time
from datetime import datetime
from .config import DebugLogConfig
from .datapoints import DataPoints, MasterKeys
from .exceptions import GatewayConnectError, GatewayIOError, UnknownApiCommand
from .gateway_api import GatewayApi
from .gateway_device import GatewayDevice
from .gateway_http import GatewayHttp
from .gateway_tcp import GatewayTcp
from .utility import natural_sort_dict, ver_str_to_num


class GatewayDriver(GatewayDevice):
    def __init__(self, plugin_instance):

        # get instance
        self._plugin_instance = plugin_instance
        self.logger = self._plugin_instance.logger

        # get interface config
        self.gw_config = self._plugin_instance.gw_config

        # now initialize my superclasses
        super().__init__(plugin_instance)

        # get a GatewayApi object to handle the interaction with the API
        try:
            self.logger.info('Init connection to Ecowitt Gateway via API')
            self.api = GatewayApi(plugin_instance)
        except Exception as e:
            self.api = None
            raise GatewayConnectError(e)

        # get a GatewayHttp object to handle any HTTP requests
        if self.gateway_model in self.gw_config.known_models_with_get_request:
            try:
                self.logger.info('Init connection to Ecowitt Gateway via HTTP requests')
                self.http = GatewayHttp(plugin_instance)
            except Exception as e:
                self.http = None
                raise GatewayConnectError(e)
        else:
            if DebugLogConfig.gateway:
                self.logger.debug('Ecowitt Gateway does not support interface via HTTP requests')
            self.http = None

        # get a GatewayTCP object to handle data from server upload
        if bool(self.gw_config.post_server_cycle):
            self.logger.debug(
                f'Receiving ECOWITT data has been enabled. Data upload with an interval of {self.gw_config.post_server_cycle}s will be set.'
            )
            try:
                self.logger.info('Init connection to Ecowitt Gateway via HTTP Post')
                self.tcp = GatewayTcp(plugin_instance, self.get_current_tcp_data)
            except Exception as e:
                self.tcp = None
                raise GatewayConnectError(e)
        else:
            if DebugLogConfig.gateway:
                self.logger.debug('Interface via HTTP Post not activated')
            self.tcp = None

    def run(self):
        """Run method for Gateway driver"""
        if self.tcp:
            self.set_custom_params(
                custom_host=self.gw_config.post_server_ip,
                custom_port=self.gw_config.post_server_port,
                custom_interval=self.gw_config.post_server_cycle,
            )
            self.set_usr_path()
            self.tcp.run_server()

    def stop(self):
        """Stop method for Gateway driver"""
        if self.tcp:
            self.tcp.stop_server()

    #############################################################
    #  Data Collections and Update Methods
    #############################################################

    def get_current_api_data(self) -> None:
        """Get all current sensor data from API and process it.

        Return current sensor data, battery state data and signal state data for each sensor. The current sensor data consists of sensor data
        available through multiple API api_commands. Each API command response is parsed and the results accumulated in a dictionary. Battery and signal
        state for each sensor is added to this dictionary. The dictionary is timestamped and the timestamped accumulated data is returned. If the
        API does not return any data a suitable exception will have been raised.
        """

        # Now obtain the bulk of the current sensor data via the API. If the data cannot be obtained we will see a GWIOError exception
        parsed_data = self.api.get_livedata()
        if DebugLogConfig.gateway:
            self.logger.debug(f'live_api_data={parsed_data}')
        # add the datetime to the data dict in case our data does not come with one
        if DataPoints.TIME[0] not in parsed_data:
            parsed_data[DataPoints.TIME[0]] = datetime.now().replace(microsecond=0)
        # add the timestamp to the data dict in case our data does not come with one
        if MasterKeys.TIMESTAMP not in parsed_data:
            parsed_data[MasterKeys.TIMESTAMP] = int(time.time())

        # now update our parsed data with the parsed rain data if we have any
        try:
            parsed_rain_data = self.api.read_rain()
        except UnknownApiCommand:
            parsed_rain_data = None
        except GatewayIOError:
            parsed_rain_data = None
            pass

        if DebugLogConfig.gateway:
            self.logger.debug(f'{parsed_rain_data=}')
        if parsed_rain_data is not None:
            parsed_data.update(parsed_rain_data)

        # add sensor battery data
        try:
            parsed_sensor_state_data = self.api.get_current_sensor_state()
        except GatewayIOError:
            parsed_sensor_state_data = None
            pass

        if DebugLogConfig.gateway:
            self.logger.debug(f'{parsed_sensor_state_data=}')
        if parsed_sensor_state_data is not None:
            parsed_data.update(parsed_sensor_state_data)

        # log the parsed data
        if DebugLogConfig.gateway:
            self.logger.debug(f'{parsed_data=}')

        # hand over parsed data
        self._plugin_instance.process_data('api', self._post_process_data(parsed_data, 'api'))

    def get_current_http_data(self) -> None:
        """Get all current sensor data from HTTP Get request and process it."""

        parsed_data = self.http.get_livedata()
        if not parsed_data:
            return
        if DebugLogConfig.gateway:
            self.logger.debug(f'live_http_data={parsed_data}')

        self._plugin_instance.process_data('http', self._post_process_data(parsed_data, 'http'))

    def get_current_tcp_data(self, parsed_data: dict) -> None:
        """callback function for already parsed live data from tcp upload and process it."""

        if DebugLogConfig.gateway:
            self.logger.debug(f'POST: {parsed_data=}')
        self._plugin_instance.process_data('post', self._post_process_data(parsed_data, 'post'))

    def _post_process_data(self, data: dict, source: str) -> dict:

        packet = {}

        # put timestamp and datetime to paket if not present
        if MasterKeys.TIMESTAMP not in data:
            packet[MasterKeys.TIMESTAMP] = int(time.time())
        if DataPoints.TIME[0] not in data:
            packet[DataPoints.TIME[0]] = datetime.now().replace(microsecond=0)

        # complete brightness and solar radiation, the sun duration needs the latter
        self.add_light_data(data)

        # get the number of lightning strikes since the last data from the total of the day
        self.calculate_lightning_count(data, source)
        data[DataPoints.THUNDERSTORM_WARNING[0]] = self.get_thunderstorm_warning(data)

        # these are only calculated for the data polled via API
        if source == 'api':
            # if not already determined, determine which cumulative rain field will be used to determine the per period rain field
            if not self.rain_mapping_confirmed:
                self.get_cumulative_rain_field(data)

            # get the rainfall for this period from total
            self.calculate_rain(data)

            # add wind_avg
            self.add_wind_avg(data)

            # add sun duration
            self.add_sun_duration(data)

            # add pressure trend
            self.add_pressure_trend(data)

        # add calculated data
        self.add_temp_data(data)
        self.add_wind_data(data)

        if self.gw_config.show_sensor_warning:
            # add sensor warning data field
            self.check_sensors(data, self.api.sensors.get_connected_addresses())

        if self.gw_config.show_battery_warning:
            # add battery warning data field
            self.check_battery(data, self.api.sensors.get_battery_description_data())

        if self.gw_config.show_storm_warning:
            # add storm warning data field
            data[DataPoints.STORM_WARNING[0]] = self.get_storm_warning()

        if self.gw_config.show_leakage_warning:
            # add leakage warning data field
            data[DataPoints.LEAKAGE_WARNING[0]] = self.get_leakage_warning(data)

        if self.gw_config.show_fw_update_available:
            # add show_fw_update_available field
            data[DataPoints.FIRMWARE_UPDATE_AVAILABLE[0]] = self.gw_config.fw_update_available

        # check data
        self.check_ws_warning(data, self.gw_config.show_weatherstation_warning)

        # add the data to the empty packet
        packet.update(data)

        # log the packet
        self.logger.debug(f'postprocessed packet={natural_sort_dict(packet)}')

        return packet

    #############################################################
    #  Gateway Device Properties
    #############################################################

    @property
    def ip_address(self):
        """The gateway device IP address."""

        return self.gw_config.ip_address

    @property
    def port(self):
        """The gateway device port number."""

        return self.gw_config.port

    @property
    def gateway_model(self):
        """Gateway device model."""

        return self.gw_config.model

    @property
    def mac_address(self):
        """Gateway device MAC address."""

        return self.gw_config.mac

    @property
    def firmware_version(self):
        """Gateway device firmware version."""

        return self.api.get_firmware_version()

    #############################################################
    #  Gateway Device Methods
    #############################################################

    def reboot(self):
        """Reboot the Gateway"""

        response = self.api.set_reboot()
        return 'SUCCESS' if response and response[4] == 0 else 'FAIL'

    def reset(self):
        """Reset the Gateway"""

        response = self.api.set_reset()
        return 'SUCCESS' if response and response[4] == 0 else 'FAIL'

    def update_firmware(self):
        """Update the Gateway firmware."""

        response = self.api.set_firmware_update()
        return 'SUCCESS' if response[4] == 0 else 'FAIL'

    def set_usr_path(
        self,
        custom_ecowitt_path: str = '/data/report/',
        custom_wu_path: str = '/weatherstation/updateweatherstation.php?',
    ):
        """Check od usr_path need to be set and set if required.

        :param custom_ecowitt_path: path for ecowitt data upload
        :param custom_wu_path: path for wu data upload
        """

        current_usr_path = self.api.get_usr_path()
        _ecowitt_path = current_usr_path['ecowitt_path']
        _wu_path = current_usr_path['wu_path']

        if DebugLogConfig.gateway:
            self.logger.debug(
                f"To be set customized path: Ecowitt: current='{_ecowitt_path}' vs. new='{custom_ecowitt_path}' and WU: current='{_wu_path}' vs. new='{custom_wu_path}'"
            )

        if not (_ecowitt_path == custom_ecowitt_path and _wu_path == custom_wu_path):
            if DebugLogConfig.gateway:
                self.logger.debug(
                    f"Need to set customized path: Ecowitt: current='{_ecowitt_path}' vs. new='{custom_ecowitt_path}' and WU: current='{_wu_path}' vs. new='{custom_wu_path}'"
                )
            response = self.api.set_usr_path(custom_ecowitt_path, custom_wu_path)
            result = 'SUCCESS' if response[4] == 0 else 'FAIL'
        else:
            if DebugLogConfig.gateway:
                self.logger.debug('Customized Path settings already correct; No need to write it')
            result = 'NO NEED'

        if result in ['SUCCESS', 'NO NEED']:
            self.logger.debug(f'set_usr_path: {result}')
        else:
            self.logger.error(f'Error during setting set_usr_path: {result=}')

        return result

    def set_custom_params(
        self,
        custom_server_id: str = '',
        custom_password: str = '',
        custom_host: str = None,
        custom_port: int = None,
        custom_interval: int = None,
        custom_type: bool = False,
        custom_enabled: bool = True,
    ) -> str:
        """
        Set customer parameter for Ecowitt data to receive

        :param custom_server_id: custom_server_id
        :param custom_password: custom_password
        :param custom_host: Ip address of customer host
        :param custom_port: port of customer host
        :param custom_interval: cycle of data upload
        :param custom_type: type of custom data upload
        :param custom_enabled: enable / disable custom upload
        """

        self.gw_config.custom_params = self.api.get_custom_params()
        new_custom_params = {
            'id': custom_server_id,
            'password': custom_password,
            'server': custom_host,
            'port': custom_port,
            'interval': custom_interval,
            'type': int(custom_type),
            'active': int(custom_enabled),
        }

        if new_custom_params.items() <= self.gw_config.custom_params.items():
            if DebugLogConfig.gateway:
                self.logger.debug('Customized Server settings already correct; No need to do it again')
            result = 'NO NEED'
        else:
            if DebugLogConfig.gateway:
                self.logger.debug(f'Request to set customized server: current setting={self.gw_config.custom_params}')
                self.logger.debug(f'Request to set customized server:     new setting={new_custom_params}')
            response = self.api.set_custom_params(
                custom_server_id,
                custom_password,
                custom_host,
                custom_port,
                custom_interval,
                custom_type,
                custom_enabled,
            )
            result = 'SUCCESS' if response[4] == 0 else 'FAIL'

        if result in ['SUCCESS', 'NO NEED']:
            self.logger.debug(f'set_custom_params: {result}')
        else:
            self.logger.error(f'Error during setting custom params: {result=}')
        return result

    def is_firmware_update_available_file(self) -> tuple:
        """Check if firmware update is available for Gateways not support http requests"""

        try:
            fw_info = requests.get(self.gw_config.FW_UPDATE_URL, timeout=self.gw_config.request_timeout)
        except requests.RequestException as e:
            self.logger.warning(f'Firmware information could not be loaded: {e}')
            return None, 'unknown', []
        if DebugLogConfig.gateway:
            self.logger.debug(
                f'check_firmware_update: getting firmware update info from {self.gw_config.FW_UPDATE_URL} results in status={fw_info.status_code}'
            )

        if fw_info.status_code == 200:
            # establish configparser, read response text and extract information for given model
            fw_update_info = ConfigParser(allow_no_value=True, strict=False)
            fw_update_info.read_string(fw_info.text)
            latest_firmware = fw_update_info.get(self.gateway_model, 'VER', fallback='unknown')

            if latest_firmware == 'unknown':
                self.logger.debug(f'No information for {self.gateway_model} within firmware information file.')
                return None, latest_firmware, []

            if (
                ver_str_to_num(latest_firmware)
                and ver_str_to_num(self.firmware_version)
                and (ver_str_to_num(latest_firmware) > ver_str_to_num(self.firmware_version))
            ):
                remote_firmware_notes = fw_update_info.get(self.gateway_model, 'NOTES', fallback='')
                remote_firmware_notes = remote_firmware_notes.split(';')

                if DebugLogConfig.gateway:
                    self.logger.debug(f'{remote_firmware_notes=}')

                return True, latest_firmware, remote_firmware_notes

            else:
                return False, latest_firmware, []

        return None, 'unknown', []

    def is_firmware_update_available(self) -> bool:
        """Whether a device firmware update is available or not.

        Return True if a device firmware update is available or False otherwise."""

        result = self.http.is_new_firmware_available() if self.http else self.is_firmware_update_available_file()[0]
        self.gw_config.fw_update_available = result
        return result
