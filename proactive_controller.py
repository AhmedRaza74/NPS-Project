#!/usr/bin/env python3
"""Preinstall OpenFlow 1.3 forwarding rules for topology.py."""

from ryu.controller import ofp_event
from ryu.controller.handler import (
    CONFIG_DISPATCHER, MAIN_DISPATCHER, DEAD_DISPATCHER, set_ev_cls,
)

from reactive_controller import ReactiveController


class ProactiveController(ReactiveController):
    LOG_FILENAME = 'proactive_logs.csv'

    def __init__(self, *args, **kwargs):
        super(ProactiveController, self).__init__(*args, **kwargs)
        # Read before switches connect; the polling thread may not have run yet.
        self.blocked = True
        try:
            value = self.policy_path.read_text().strip().lower()
            if value in ('allow', 'block'):
                self.blocked = value == 'block'
            else:
                self.logger.warning('Invalid startup policy %r; starting blocked', value)
        except OSError as exc:
            self.logger.warning('Cannot read startup policy; starting blocked: %s', exc)

    @set_ev_cls(ofp_event.EventOFPSwitchFeatures, CONFIG_DISPATCHER)
    def switch_connected(self, ev):
        datapath = ev.msg.datapath
        parser = datapath.ofproto_parser

        self.install_flow(datapath, 0, parser.OFPMatch(), [],
                          description='TABLE_MISS_DROP')
        if datapath.id not in (1, 2, 3):
            self.logger.error('Unknown switch %s; expected s1, s2 or s3', datapath.id)
            return

        self.datapaths[datapath.id] = datapath
        # Also remove any old policy rules when reconnecting in allow mode.
        self.apply_policy(datapath, self.blocked)

        # shortcut: ports match topology.py, update these routes if the topology changes.
        for host in range(1, 13):
            host_switch = (host - 1) // 4 + 1
            if host_switch == datapath.id:
                out_port = (host - 1) % 4 + 1
            elif datapath.id == 2 and host_switch == 3:
                out_port = 6
            else:
                out_port = 5

            destination = '00:00:00:00:00:{:02x}'.format(host)
            self.install_flow(
                datapath, 10, parser.OFPMatch(eth_dst=destination),
                [parser.OFPActionOutput(out_port)], dst=destination,
                description='OUTPUT:{}'.format(out_port),
            )

        # ARP requests need broadcast forwarding; the shared topology has no loops.
        self.install_flow(
            datapath, 1, parser.OFPMatch(eth_dst='ff:ff:ff:ff:ff:ff'),
            [parser.OFPActionOutput(datapath.ofproto.OFPP_FLOOD)],
            dst='ff:ff:ff:ff:ff:ff', description='BROADCAST_FLOOD',
        )

    @set_ev_cls(ofp_event.EventOFPPacketIn, MAIN_DISPATCHER)
    def packet_received(self, ev):
        self.packet_in_count += 1
        self.record('PACKET_IN', ev.msg.datapath,
                    in_port=ev.msg.match.get('in_port', ''),
                    action='UNEXPECTED_PACKET_DROP')

    @set_ev_cls(ofp_event.EventOFPStateChange, DEAD_DISPATCHER)
    def switch_disconnected(self, ev):
        if self.datapaths.get(ev.datapath.id) is ev.datapath:
            del self.datapaths[ev.datapath.id]
