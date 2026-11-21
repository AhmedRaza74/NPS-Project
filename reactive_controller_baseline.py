#!/usr/bin/env python3
"""Custom reactive forwarding application using OpenFlow 1.3."""

import csv
from datetime import datetime, timezone
from pathlib import Path

from ryu.base import app_manager
from ryu.controller import ofp_event
from ryu.controller.handler import CONFIG_DISPATCHER, MAIN_DISPATCHER
from ryu.controller.handler import set_ev_cls
from ryu.ofproto import ofproto_v1_3
from ryu.lib.packet import packet, ethernet, ether_types


class ReactiveController(app_manager.RyuApp):
    OFP_VERSIONS = [ofproto_v1_3.OFP_VERSION]

    def __init__(self, *args, **kwargs):
        super(ReactiveController, self).__init__(*args, **kwargs)
        self.mac_tables = {}
        self.packet_in_count = 0
        self.flow_mod_count = 0

        log_path = Path(__file__).resolve().parent / 'reactive_logs.csv'
        self.log_file = log_path.open('w', newline='', buffering=1)
        self.csv_log = csv.writer(self.log_file)
        self.csv_log.writerow([
            'timestamp_utc', 'event', 'switch_id',
            'source_mac', 'destination_mac', 'in_port',
            'action', 'packet_in_count', 'flow_mod_count'
        ])
        self.logger.info("CSV log: %s", log_path)

    def record(self, event, datapath, src='', dst='',
               in_port='', action=''):
        self.csv_log.writerow([
            datetime.now(timezone.utc).isoformat(),
            event, datapath.id, src, dst, in_port, action,
            self.packet_in_count, self.flow_mod_count
        ])
        self.logger.info(
            "%s switch=%s src=%s dst=%s in_port=%s action=%s",
            event, datapath.id, src, dst, in_port, action
        )

    def install_flow(self, datapath, priority, match, actions,
                     src='', dst='', in_port='', description=''):
        parser = datapath.ofproto_parser
        ofproto = datapath.ofproto

        instructions = [
            parser.OFPInstructionActions(
                ofproto.OFPIT_APPLY_ACTIONS, actions
            )
        ]

        flow_mod = parser.OFPFlowMod(
            datapath=datapath,
            priority=priority,
            match=match,
            instructions=instructions
        )
        datapath.send_msg(flow_mod)
        self.flow_mod_count += 1
        self.record(
            'FLOW_MOD_SENT', datapath, src, dst,
            in_port, description
        )

    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def switch_connected(self, ev):
        datapath = ev.msg.datapath
        parser = datapath.ofproto_parser
        ofproto = datapath.ofproto

        self.mac_tables[datapath.id] = {}

        # Unmatched packets are sent in full to the controller.
        match = parser.OFPMatch()
        actions = [
            parser.OFPActionOutput(
                ofproto.OFPP_CONTROLLER,
                ofproto.OFPCML_NO_BUFFER
            )
        ]

        self.install_flow(
            datapath, 0, match, actions,
            description='TABLE_MISS_TO_CONTROLLER'
        )

    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def packet_received(self, ev):
        msg = ev.msg
        datapath = msg.datapath
        parser = datapath.ofproto_parser
        ofproto = datapath.ofproto
        in_port = msg.match['in_port']

        self.packet_in_count += 1

        pkt = packet.Packet(msg.data)
        eth = pkt.get_protocol(ethernet.ethernet)

        if eth is None:
            self.record('PACKET_IN', datapath, action='NO_ETHERNET')
            return

        src, dst = eth.src, eth.dst

        if eth.ethertype == ether_types.ETH_TYPE_LLDP:
            self.record(
                'PACKET_IN', datapath, src, dst,
                in_port, 'IGNORE_LLDP'
            )
            return

        mac_table = self.mac_tables.setdefault(datapath.id, {})
        mac_table[src] = in_port

        # Unknown destinations are flooded on this loop-free topology.
        out_port = mac_table.get(dst, ofproto.OFPP_FLOOD)
        actions = [parser.OFPActionOutput(out_port)]

        description = (
            'FLOOD' if out_port == ofproto.OFPP_FLOOD
            else 'OUTPUT:{}'.format(out_port)
        )

        self.record(
            'PACKET_IN', datapath, src, dst, in_port, description
        )

        # Install forwarding only after the destination port is known.
        if out_port != ofproto.OFPP_FLOOD:
            match = parser.OFPMatch(
                in_port=in_port,
                eth_src=src,
                eth_dst=dst
            )
            self.install_flow(
                datapath, 10, match, actions,
                src, dst, in_port, description
            )

        # Forward the packet that triggered this Packet-In.
        data = None
        if msg.buffer_id == ofproto.OFP_NO_BUFFER:
            data = msg.data

        packet_out = parser.OFPPacketOut(
            datapath=datapath,
            buffer_id=msg.buffer_id,
            in_port=in_port,
            actions=actions,
            data=data
        )
        datapath.send_msg(packet_out)

    @set_ev_cls(ofp_event.EventOFPErrorMsg,
                [CONFIG_DISPATCHER, MAIN_DISPATCHER])
    def switch_error(self, ev):
        msg = ev.msg
        self.logger.error(
            "OPENFLOW_ERROR switch=%s type=%s code=%s data=%s",
            msg.datapath.id, msg.type, msg.code, msg.data.hex()
        )

    def close(self):
        self.log_file.close()
        super(ReactiveController, self).close()
