# `KiCad Symbols` Glyph & Ligature Reference (141 Symbols)

Auto-generated from `catalog.json` via `kicad-symbols-ttf sync-skill-ref`.

- **Case-insensitive `liga` keywords**: type any keyword below as a standalone word (bounded by spaces, punctuation, or start/end of text) with `font-variant-ligatures: common-ligatures` enabled.
- **Private Use Area (PUA)**: every symbol has a stable single-character codepoint in `U+E000`–`U+E0AB`.
- **Standard Unicode**: Earth Ground (`U+23DA` `⏚`), Fuse (`U+23DB` `⏛`), Direct Current (`U+2393` `⎓`), Alternating Current (`U+23E6` `⏦`), plus ASCII, `Ω`, `µ`, `±`, `°`.

## Passives (23)

| Symbol | Primary Keyword | Alias Keywords | Codepoint | Unicode |
|---|---|---|---|---|
| Resistor (US/IEEE) | `resistor` | `res`, `r_us` | `U+E000` | — |
| Resistor (IEC) | `resistor_iec` | `res_iec` | `U+E001` | — |
| Potentiometer (US/IEEE) | `potentiometer` | `pot` | `U+E002` | — |
| Potentiometer (IEC) | `potentiometer_iec` | `pot_iec` | `U+E003` | — |
| Variable Resistor / Rheostat | `resistor_variable` | `rheostat`, `rvar` | `U+E004` | — |
| Trimmer Potentiometer | `trimmer` | `trimpot`, `resistor_trim` | `U+E005` | — |
| Photoresistor (LDR) | `photoresistor` | `ldr` | `U+E006` | — |
| Current Shunt Resistor | `shunt` | `r_shunt` | `U+E007` | — |
| Capacitor | `capacitor` | `cap` | `U+E008` | — |
| Polarized Capacitor (US/IEEE) | `capacitor_polarized` | `cap_pol`, `electrolytic`, `ecap` | `U+E009` | — |
| Polarized Capacitor (IEC) | `capacitor_polarized_iec` | `cap_pol_iec` | `U+E00A` | — |
| Variable Capacitor | `capacitor_variable` | `cap_var` | `U+E00B` | — |
| Feedthrough Capacitor | `capacitor_feedthrough` | `feedthrough` | `U+E00C` | — |
| Inductor | `inductor` | `ind`, `coil` | `U+E00D` | — |
| Magnetic-Core Inductor | `inductor_core` | `ind_core`, `inductor_iron` | `U+E00E` | — |
| Ferrite-Core Inductor | `inductor_ferrite` | `ind_ferrite` | `U+E00F` | — |
| Ferrite Bead | `ferrite_bead` | `ferrite`, `bead` | `U+E010` | — |
| Coupled Inductor | `coupled_inductor` | `coupled` | `U+E011` | — |
| Common-Mode Choke | `common_mode_choke` | `cmc`, `choke` | `U+E012` | — |
| Transformer | `transformer` | `xfmr` | `U+E013` | — |
| Memristor | `memristor` | — | `U+E014` | — |
| Quartz Crystal | `crystal` | `xtal`, `quartz` | `U+E015` | — |
| Ceramic Resonator | `resonator` | — | `U+E016` | — |

## Diodes & Optoelectronics (13)

| Symbol | Primary Keyword | Alias Keywords | Codepoint | Unicode |
|---|---|---|---|---|
| Diode | `diode` | `rectifier_diode` | `U+E020` | — |
| Diode (Unfilled / IEC) | `diode_open` | `diode_iec` | `U+E021` | — |
| Schottky Diode | `schottky` | `diode_schottky` | `U+E022` | — |
| Zener Diode | `zener` | `diode_zener` | `U+E023` | — |
| Bidirectional TVS Diode | `tvs` | `diode_tvs` | `U+E024` | — |
| Varactor / Varicap Diode | `varactor` | `varicap`, `diode_varactor` | `U+E025` | — |
| Tunnel Diode | `tunnel_diode` | `diode_tunnel` | `U+E026` | — |
| Light-Emitting Diode (LED) | `led` | `light_diode` | `U+E027` | — |
| Bidirectional Dual LED | `led_dual` | `bicolor_led` | `U+E028` | — |
| Photodiode | `photodiode` | `pd` | `U+E029` | — |
| Laser Diode | `laser_diode` | `laser` | `U+E02A` | — |
| Bridge Rectifier | `bridge_rectifier` | `bridge`, `graetz` | `U+E02B` | — |
| Optocoupler / Optoisolator | `optocoupler` | `opto`, `isolator` | `U+E02C` | — |

## Transistors & Thyristors (27)

| Symbol | Primary Keyword | Alias Keywords | Codepoint | Unicode |
|---|---|---|---|---|
| N-Channel MOSFET | `nmos` | `mosfet`, `nfet`, `fet` | `U+E030` | — |
| P-Channel MOSFET | `pmos` | `pfet`, `mosfet_p` | `U+E031` | — |
| Depletion N-MOSFET | `nmos_depletion` | `nmos_dep` | `U+E032` | — |
| Depletion P-MOSFET | `pmos_depletion` | `pmos_dep` | `U+E033` | — |
| NPN Bipolar Transistor | `npn` | `bjt`, `transistor` | `U+E034` | — |
| PNP Bipolar Transistor | `pnp` | `bjt_p` | `U+E035` | — |
| NPN Darlington Pair | `npn_darlington` | `darlington` | `U+E036` | — |
| PNP Darlington Pair | `pnp_darlington` | — | `U+E037` | — |
| NPN Phototransistor | `phototransistor` | `opto_npn` | `U+E038` | — |
| N-Channel JFET | `njfet` | `jfet` | `U+E039` | — |
| P-Channel JFET | `pjfet` | `jfet_p` | `U+E03A` | — |
| N-Channel IGBT | `igbt` | `nigbt` | `U+E03B` | — |
| N-Channel MOSFET (Uncircled) | `nmos_bare` | `mosfet_bare`, `nfet_bare`, `fet_bare` | `U+E0A0` | — |
| P-Channel MOSFET (Uncircled) | `pmos_bare` | `pfet_bare`, `mosfet_p_bare` | `U+E0A1` | — |
| Depletion N-MOSFET (Uncircled) | `nmos_depletion_bare` | `nmos_dep_bare` | `U+E0A2` | — |
| Depletion P-MOSFET (Uncircled) | `pmos_depletion_bare` | `pmos_dep_bare` | `U+E0A3` | — |
| NPN Bipolar Transistor (Uncircled) | `npn_bare` | `bjt_bare`, `transistor_bare` | `U+E0A4` | — |
| PNP Bipolar Transistor (Uncircled) | `pnp_bare` | `bjt_p_bare` | `U+E0A5` | — |
| NPN Darlington Pair (Uncircled) | `npn_darlington_bare` | `darlington_bare` | `U+E0A6` | — |
| PNP Darlington Pair (Uncircled) | `pnp_darlington_bare` | — | `U+E0A7` | — |
| NPN Phototransistor (Uncircled) | `phototransistor_bare` | `opto_npn_bare` | `U+E0A8` | — |
| N-Channel JFET (Uncircled) | `njfet_bare` | `jfet_bare` | `U+E0A9` | — |
| P-Channel JFET (Uncircled) | `pjfet_bare` | `jfet_p_bare` | `U+E0AA` | — |
| N-Channel IGBT (Uncircled) | `igbt_bare` | `nigbt_bare` | `U+E0AB` | — |
| SCR / Thyristor | `scr` | `thyristor` | `U+E03C` | — |
| TRIAC | `triac` | — | `U+E03D` | — |
| DIAC | `diac` | — | `U+E03E` | — |

## Protection & Sensors (15)

| Symbol | Primary Keyword | Alias Keywords | Codepoint | Unicode |
|---|---|---|---|---|
| Fuse | `fuse` | — | `U+E040` | `U+23DB` |
| Resettable Polyfuse (PPTC) | `polyfuse` | `ptc_fuse`, `resettable_fuse` | `U+E041` | — |
| Circuit Breaker (US/IEEE) | `circuit_breaker` | `breaker` | `U+E042` | — |
| Circuit Breaker (IEC) | `circuit_breaker_iec` | `breaker_iec` | `U+E043` | — |
| Varistor / MOV (US/IEEE) | `varistor` | `mov` | `U+E044` | — |
| Varistor / MOV (IEC) | `varistor_iec` | `mov_iec` | `U+E045` | — |
| ESD Spark Gap | `spark_gap` | `sparkgap` | `U+E046` | — |
| Gas Discharge Tube (GDT) | `gdt` | `gas_tube` | `U+E047` | — |
| NTC Thermistor (US/IEEE) | `thermistor_ntc` | `ntc`, `thermistor` | `U+E048` | — |
| PTC Thermistor (US/IEEE) | `thermistor_ptc` | `ptc` | `U+E049` | — |
| Thermistor (IEC) | `thermistor_iec` | — | `U+E04A` | — |
| Thermocouple | `thermocouple` | `tc` | `U+E04B` | — |
| Resistive Heater | `heater` | — | `U+E04C` | — |
| Peltier / Thermoelectric Cooler | `peltier` | `tec` | `U+E04D` | — |
| Hall-Effect Sensor | `hall_sensor` | `hall` | `U+E04E` | — |

## Power, Grounds & Sources (17)

| Symbol | Primary Keyword | Alias Keywords | Codepoint | Unicode |
|---|---|---|---|---|
| Earth Ground | `gnd` | `ground`, `earth`, `earth_gnd` | `U+E050` | `U+23DA` |
| Signal / Reference Ground (GND) | `gnd_signal` | `agnd`, `sgnd`, `gnd_tri` | `U+E051` | — |
| Power / Chassis Ground (GNDPWR) | `gnd_power` | `gndpwr`, `pgnd`, `gnd_chassis`, `chassis`, `cgnd` | `U+E052` | — |
| Digital Ground (GNDD) | `gnd_digital` | `gndd`, `dgnd`, `gnd_bar` | `U+E053` | — |
| Protective Earth (PE) | `earth_protective` | `protective_earth`, `pe` | `U+E054` | — |
| Clean / Noiseless Earth | `earth_clean` | — | `U+E055` | — |
| Positive Supply Rail (VCC) | `vcc` | `vdd`, `supply` | `U+E056` | — |
| Positive DC Rail (+VDC) | `vdc_rail` | `dc_rail`, `plus_vdc` | `U+E057` | — |
| AC Supply Rail | `vac_rail` | `ac_rail` | `U+E05E` | — |
| Power Flag | `pwr_flag` | `power_flag` | `U+E05F` | — |
| Single Battery Cell | `battery_cell` | `cell` | `U+E058` | — |
| Multi-Cell Battery | `battery` | `batt` | `U+E059` | — |
| Solar / Photovoltaic Cell | `solar_cell` | `solar`, `pv` | `U+E05A` | — |
| DC Voltage Source | `source_dc` | `dc_source`, `vdc` | `U+E05B` | — |
| AC Sine Source | `source_ac` | `ac_source`, `vac`, `vsin` | `U+E05C` | — |
| Current Source | `source_current` | `current_source`, `idc` | `U+E05D` | — |
| Pulse / Square-Wave Source | `source_pulse` | `pulse`, `vpulse`, `clock_source` | `U+E092` | — |

## Switches, Relays & Connectors (15)

| Symbol | Primary Keyword | Alias Keywords | Codepoint | Unicode |
|---|---|---|---|---|
| Switch (SPST) | `switch_spst` | `spst`, `switch`, `sw` | `U+E060` | — |
| Switch (SPDT) | `switch_spdt` | `spdt` | `U+E061` | — |
| Switch (DPST) | `switch_dpst` | `dpst` | `U+E062` | — |
| Switch (DPDT) | `switch_dpdt` | `dpdt` | `U+E063` | — |
| Pushbutton (Normally Open) | `pushbutton_no` | `pushbutton`, `push_no`, `pb`, `btn` | `U+E064` | — |
| Pushbutton (Normally Closed) | `pushbutton_nc` | `push_nc` | `U+E065` | — |
| Magnetic Reed Switch | `reed_switch` | `reed` | `U+E066` | — |
| Rotary Encoder | `rotary_encoder` | `encoder` | `U+E067` | — |
| Relay (SPST-NO) | `relay_spst` | `relay` | `U+E068` | — |
| Relay (SPDT) | `relay_spdt` | — | `U+E069` | — |
| Solder Jumper (Open) | `solder_jumper` | `jumper` | `U+E06A` | — |
| Solder Jumper (Bridged) | `solder_jumper_bridged` | `jumper_bridged` | `U+E06B` | — |
| Test Point | `test_point` | `testpoint`, `tp` | `U+E06C` | — |
| Coaxial Connector (SMA/BNC) | `coax` | `bnc`, `sma` | `U+E06D` | — |
| DC Barrel Jack | `barrel_jack` | `dc_jack` | `U+E06E` | — |

## Analog & Logic Gates (13)

| Symbol | Primary Keyword | Alias Keywords | Codepoint | Unicode |
|---|---|---|---|---|
| Integrated Circuit (Routed Traces) | `ic` | `chip`, `mcu`, `asic`, `soc`, `ic_traces` | `U+E07A` | — |
| Quad Flat Package IC (QFP/QFN) | `ic_qfp` | `qfp`, `qfn`, `tqfp`, `lqfp`, `ic_quad` | `U+E07B` | — |
| Dual In-Line Package IC (DIP) | `ic_dip` | `dip`, `dip8`, `pdip`, `soic` | `U+E07C` | — |
| Operational Amplifier | `opamp` | `op_amp` | `U+E070` | — |
| Voltage Comparator | `comparator` | `comp` | `U+E071` | — |
| Logic Buffer | `gate_buffer` | `buffer`, `buf` | `U+E072` | — |
| Inverter (NOT Gate) | `gate_not` | `not_gate`, `inverter`, `inv` | `U+E073` | — |
| Schmitt-Trigger Inverter | `gate_schmitt` | `schmitt`, `schmitt_trigger` | `U+E074` | — |
| AND Gate | `gate_and` | `and_gate` | `U+E075` | — |
| NAND Gate | `gate_nand` | `nand_gate`, `nand` | `U+E076` | — |
| OR Gate | `gate_or` | `or_gate` | `U+E077` | — |
| NOR Gate | `gate_nor` | `nor_gate`, `nor` | `U+E078` | — |
| XOR Gate | `gate_xor` | `xor_gate`, `xor` | `U+E079` | — |

## Transducers, RF, Motors & Safety (18)

| Symbol | Primary Keyword | Alias Keywords | Codepoint | Unicode |
|---|---|---|---|---|
| Loudspeaker | `speaker` | `spk` | `U+E080` | — |
| Piezo Buzzer | `buzzer` | `piezo` | `U+E081` | — |
| Microphone | `microphone` | `mic` | `U+E082` | — |
| Indicator Lamp | `lamp` | `bulb` | `U+E083` | — |
| Neon Lamp | `lamp_neon` | `neon` | `U+E084` | — |
| DC Motor | `motor_dc` | `dc_motor`, `motor` | `U+E085` | — |
| AC Motor | `motor_ac` | `ac_motor` | `U+E086` | — |
| Bipolar Stepper Motor | `motor_stepper` | `stepper` | `U+E087` | — |
| Cooling Fan | `fan` | — | `U+E088` | — |
| Antenna | `antenna` | `ant` | `U+E089` | — |
| Dipole Antenna | `antenna_dipole` | `dipole` | `U+E08A` | — |
| Loop Antenna | `antenna_loop` | `loop_antenna` | `U+E08B` | — |
| Ammeter | `ammeter` | `amp_meter` | `U+E08C` | — |
| Voltmeter | `voltmeter` | `volt_meter` | `U+E08D` | — |
| Ohmmeter | `ohmmeter` | `ohm_meter` | `U+E08E` | — |
| Oscilloscope | `oscilloscope` | `scope` | `U+E08F` | — |
| ESD Susceptibility | `esd` | — | `U+E090` | — |
| High Voltage / Electric Shock | `high_voltage` | `hv`, `flash` | `U+E091` | — |
