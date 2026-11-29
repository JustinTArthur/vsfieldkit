"""DV pack decoders.

Each ``decode_*`` function accepts the 4 payload bytes (PC1-PC4) of a pack
and returns a dict of decoded metadata keyed by internal names. A field with
no information (all 1 bits per the standard) is omitted. Flags that have no
"no information" code of their own are omitted when their whole payload byte
is FFh, as that's how unrecorded data reads.

References:

- IEC 61834-4:1998 (+A1:2010) -- pack definitions. Section numbers below
  refer to it.
- FFmpeg libavformat/dv.c
"""
from typing import Any, Callable, Dict, Optional, Tuple

Decoded = Dict[str, Any]

_NO_INFO_BYTE = 0xFF

# Field rates, as signalled by the 50/60 flag of the VAUX SOURCE pack.
FIELD_RATE_60 = 60
FIELD_RATE_50 = 50


def _bcd(tens: int, units: int) -> Optional[int]:
    if tens > 9 or units > 9:
        return None
    return tens * 10 + units


def _bcd_byte(value: int) -> Optional[int]:
    return _bcd(value >> 4, value & 0x0F)


def _mantissa_exponent(value: int, exponent_bits: int) -> int:
    """Decodes the ``M x 10^L`` notation of the camera packs, where L is
    the least significant ``exponent_bits`` of the value and M the rest."""
    exponent = value & ((1 << exponent_bits) - 1)
    return (value >> exponent_bits) * 10 ** exponent


# ---------------------------------------------------------------------------
# 13h TITLE TIME CODE (4.4)
# ---------------------------------------------------------------------------

def _valid_time(
    hours: int,
    minutes: int,
    seconds: int,
    frames: int,
    field_rate: Optional[int] = None
) -> bool:
    """Whether BCD time digits are in range. Frames go up to 24 at 50 fields
    per second and up to 29 otherwise (including when the rate is unknown).
    """
    max_frames = 25 if field_rate == 50 else 30
    return (
        hours < 24 and minutes < 60 and seconds < 60 and frames < max_frames
    )


def decode_timecode(
    d: bytes,
    field_rate: Optional[int] = None,
    binary_group_recorded: bool = False,
) -> Decoded:
    """Decodes the title time code.

    The two upper bits of PC1 depend on context (4.4):

    - Without a TITLE BINARY GROUP pack: ``BF | 1``. BF=0 means a recording
      discontinuity exists earlier on the tape. Bit 6 is fixed at 1, and
      consumer VCRs use drop-frame time code in 525-60.
    - With a TITLE BINARY GROUP pack: ``S2 | S1``, carrying SMPTE/EBU time
      code bits 11 and 10. Bit 11 is the colour frame flag. Bit 10 is the
      drop-frame flag in 30-frame time code and unassigned in 25-frame.

    So bit 6 means drop frame only in 60-field systems. With an unknown
    ``field_rate``, drop frame isn't reported and the time code is rendered
    non-drop-frame. The seconds-frames separator follows SMPTE 258M's
    field-2 forms: ``:`` non-drop-frame, ``;`` drop-frame.
    """
    frames = _bcd((d[0] >> 4) & 0x03, d[0] & 0x0F)
    seconds = _bcd((d[1] >> 4) & 0x07, d[1] & 0x0F)
    minutes = _bcd((d[2] >> 4) & 0x07, d[2] & 0x0F)
    hours = _bcd((d[3] >> 4) & 0x03, d[3] & 0x0F)
    if (
        frames is None or seconds is None or minutes is None or hours is None
        or not _valid_time(hours, minutes, seconds, frames, field_rate)
    ):
        return {}

    bit_7 = (d[0] >> 7) & 1
    bit_6 = (d[0] >> 6) & 1
    if field_rate == FIELD_RATE_60:
        drop_frame: Optional[bool] = bool(bit_6)
    elif field_rate == FIELD_RATE_50:
        drop_frame = False
    else:
        drop_frame = None

    separator = ';' if drop_frame else ':'
    decoded: Decoded = {
        'timecode': (
            f'{hours:02d}:{minutes:02d}:{seconds:02d}{separator}{frames:02d}'
        ),
        'timecode_frames': frames,
    }
    if drop_frame is not None:
        decoded['drop_frame'] = drop_frame
    if binary_group_recorded:
        decoded['timecode_color_frame'] = bool(bit_7)  # S2
    else:
        decoded['timecode_discontinuity'] = not bit_7  # BF=0
    return decoded


# ---------------------------------------------------------------------------
# 14h TITLE BINARY GROUP (4.5) / 64h VAUX BINARY GROUP (9.5)
# ---------------------------------------------------------------------------

# BCD acquisition-rate tags observed in the VAUX user bits of 24p-capable
# camcorders (Panasonic DVX100 series, Canon XL2). Not part of IEC 61834.
_USER_BITS_RATE_TAGS = {0x24: 24, 0x30: 30, 0x60: 60}


def _binary_groups(d: bytes) -> Optional[list]:
    """The 8 binary groups (time code user bits). PC1 holds groups 2|1, PC2
    holds 4|3 and so on."""
    if d == b'\xff\xff\xff\xff':
        return None
    groups = []
    for byte in d:
        groups.append(byte & 0x0F)
        groups.append(byte >> 4)
    return groups


def decode_title_binary_group(d: bytes) -> Decoded:
    """14h TITLE BINARY GROUP: the user bits of the title time code."""
    groups = _binary_groups(d)
    return {'binary_groups': groups} if groups else {}


def decode_vaux_binary_group(d: bytes) -> Decoded:
    """64h VAUX BINARY GROUP: the user bits of the VAUX REC TIME.

    Additionally decodes the vendor convention used by 24p-capable
    camcorders, where PC2 is a BCD acquisition rate tag (``0x24``, ``0x30``,
    ``0x60``) and, for 24p, PC3 is the frame's slot (0-4) in the 5-frame
    pulldown cycle, phase-locked so that slot = time code frame number mod 5.
    In 24p, PC1 bit 6 is set for 24p Advanced (2:3:3:2) and clear for 24p
    standard (2:3:2:3), as observed on the Panasonic AG-DVX100B. The subcode
    TITLE BINARY GROUP doesn't carry any of this (the DVX100B records time of
    day there).
    """
    groups = _binary_groups(d)
    if not groups:
        return {}
    decoded: Decoded = {'rec_binary_groups': groups}

    rate = _USER_BITS_RATE_TAGS.get(d[1])
    if rate:
        decoded['acquisition_rate'] = rate
        if rate == 24 and d[2] <= 4:
            decoded['pulldown_slot'] = d[2]
            decoded['advanced_pulldown'] = bool((d[0] >> 6) & 1)
    return decoded


# ---------------------------------------------------------------------------
# 52h/62h REC DATE (8.3 / 9.3) and 53h/63h REC TIME (8.4 / 9.4)
# ---------------------------------------------------------------------------

_WEEKDAYS = ('Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat')


def decode_recording_date(d: bytes) -> Decoded:
    daylight_saving = not ((d[0] >> 7) & 1)  # DS=0 means DST
    thirty_minutes = not ((d[0] >> 6) & 1)  # TM=0 means +30 min
    time_zone = _bcd((d[0] >> 4) & 0x03, d[0] & 0x0F)
    day = _bcd((d[1] >> 4) & 0x03, d[1] & 0x0F)
    week = (d[2] >> 5) & 0x07
    month = _bcd((d[2] >> 4) & 0x01, d[2] & 0x0F)
    year = _bcd_byte(d[3])
    if day is None or month is None or year is None:
        return {}

    full_year = year + (2000 if year < 50 else 1900)
    decoded: Decoded = {
        'rec_date': f'{full_year:04d}-{month:02d}-{day:02d}',
    }
    if week < 7:
        decoded['rec_weekday'] = _WEEKDAYS[week]
    if time_zone is not None and time_zone < 24:
        # Recorded as hours east of GMT (0-23), e.g. New York is 19.
        # Normalized here to a conventional -11:30 to +12:00 range.
        offset = time_zone * 60 + (30 if thirty_minutes else 0)
        if offset > 12 * 60:
            offset -= 24 * 60
        decoded['rec_timezone_offset_min'] = offset
        # DS shares its byte with the time zone and has no "no information"
        # code of its own, so it's only meaningful alongside a time zone.
        decoded['rec_daylight_saving'] = daylight_saving
    return decoded


def decode_recording_time(d: bytes) -> Decoded:
    frames = _bcd((d[0] >> 4) & 0x03, d[0] & 0x0F)
    seconds = _bcd((d[1] >> 4) & 0x07, d[1] & 0x0F)
    minutes = _bcd((d[2] >> 4) & 0x07, d[2] & 0x0F)
    hours = _bcd((d[3] >> 4) & 0x03, d[3] & 0x0F)
    if (
        seconds is None or minutes is None or hours is None
        or not _valid_time(hours, minutes, seconds, frames or 0)
    ):
        return {}
    decoded: Decoded = {
        'rec_time': f'{hours:02d}:{minutes:02d}:{seconds:02d}'
    }
    if frames is not None:
        decoded['rec_time_frames'] = frames
    return decoded


# ---------------------------------------------------------------------------
# 60h VAUX SOURCE (9.1)
# ---------------------------------------------------------------------------

# STYPE -> system name for 60-field and 50-field systems. Other STYPEs are
# reserved.
_SYSTEMS = {
    0b00000: {FIELD_RATE_60: '525/60', FIELD_RATE_50: '625/50'},
    0b00010: {FIELD_RATE_60: '1125/60', FIELD_RATE_50: '1250/50'},
}


def field_rate(source_pack: bytes) -> int:
    """The field rate signalled by the 50/60 flag of a VAUX SOURCE pack."""
    return FIELD_RATE_50 if (source_pack[2] >> 5) & 1 else FIELD_RATE_60


def _source(source_code: int, channel_digits: Tuple[int, int, int]):
    if source_code == 0:
        return 'Camera'
    special = (
        channel_digits[0]
        if len(set(channel_digits)) == 1 and channel_digits[0] >= 0x0E
        else None
    )
    if source_code == 1:
        return 'Line (MUSE)' if special == 0x0E else 'Line'
    if source_code == 2:
        return 'Cable'
    # source_code == 3
    if special == 0x0E:
        return 'Pre-recorded tape'
    if special == 0x0F:
        return None  # No information
    return 'Tuner'


def decode_video_source(d: bytes) -> Decoded:
    source_code = (d[2] >> 6) & 0x03
    rate = field_rate(d)
    signal_type = d[2] & 0x1F
    hundreds = d[1] & 0x0F
    channel_digits = (hundreds, d[0] >> 4, d[0] & 0x0F)

    decoded: Decoded = {
        'color': bool((d[1] >> 7) & 1),  # B/W flag: 0 = monochrome
    }
    system = _SYSTEMS.get(signal_type, {}).get(rate)
    if system:
        decoded['system'] = system

    source = _source(source_code, channel_digits)
    if source:
        decoded['source'] = source
    if source in ('Cable', 'Tuner'):
        channel = _bcd_byte(d[0])
        if channel is not None and hundreds <= 9:
            channel += hundreds * 100
            if channel > 0:
                decoded['tv_channel'] = channel

    if not (d[1] >> 6) & 1:  # EN=0: CLF is valid
        color_frame_id = (d[1] >> 4) & 0x03
        # 525-60 only defines colour frames A (0) and B (1).
        if rate == FIELD_RATE_50 or color_frame_id <= 1:
            decoded['color_frame_id'] = color_frame_id
    return decoded


# ---------------------------------------------------------------------------
# 61h VAUX SOURCE CONTROL (9.2)
# ---------------------------------------------------------------------------

_CGMS = {
    0: 'Unrestricted',
    1: 'Not used',
    2: 'One copy permitted',
    3: 'No copying'
}
_ISR = {0: 'Analog', 1: 'Digital'}
_CMP = {0: 'Once', 1: 'Twice', 2: 'Three or more'}
_SS = {
    0: 'Scrambled with audience restrictions, not descrambled',
    1: 'Scrambled without audience restrictions, not descrambled',
    2: 'Audience restrictions or descrambled with audience restrictions',
}
_REC_MODES = {
    0: 'Original',
    1: 'Reserved',
    2: 'Insert',
    3: 'Invalid recording'
}
_BROADCAST_SYSTEMS = {0: 'IEC', 1: 'ETSI'}
# BCSYS 00b: type 0 (IEC 61880, EIA-608)
_DISPLAY_MODES_IEC = {
    0: '4:3',
    1: '16:9 letterbox centre',
    2: '16:9',
}
# BCSYS 01b: type 1 (ETS 300 294)
_DISPLAY_MODES_ETSI = {
    0: '4:3',
    1: '14:9 letterbox centre',
    2: '14:9 letterbox top',
    3: '16:9 letterbox centre',
    4: '16:9 letterbox top',
    5: '>16:9 letterbox centre',
    6: '14:9 full format centre',
    7: '16:9',
}
_DISPLAY_MODES = {0: _DISPLAY_MODES_IEC, 1: _DISPLAY_MODES_ETSI}

# GENRE CATEGORY (3.3): BASIC CATEGORY (3 bits) + CATEGORY (4 bits).
# CATEGORY Eh (details recorded elsewhere) and Fh (basic category only) are
# reported as the basic category alone.
_GENRE_BASIC_CATEGORIES = (
    'Movie',
    'Music',
    'Sports',
    'Drama / Entertainment',
    'News',
    'Education / Culture',
    'Hobbies / Leisure / Living',
    'Others',
)
_GENRE_CATEGORIES = (
    (  # Movie
        'Animation', 'Action / Adventure / Spectacle',
        'Science fiction / SFX', 'War / Battle / Combat', 'Drama / Romance',
        'Fantasy', 'Comedy', 'Mystery / Suspense',
        'Horror / Occult / Splatter', 'Musical / Dance / Opera',
        'History / Biography', 'Western / Historical costume play',
        'Family / Children', 'Adult',
    ),
    (  # Music
        'Pops', "Rock / Rock'n'roll", 'Jazz and fusion',
        'Rhythm & blues / Soul / Gospel', 'House / Rap', 'Easy listening',
        'Oldies', 'Country & western / Enka', 'Latin / Reggae / Calypso',
        'Samba / Tango / Folklore', 'Chanson / Canzone / Flamenco',
        'Ethnic / World', 'Classic (Opera, vocal music)', 'Classic (Others)',
    ),
    (  # Sports
        'Track and field', 'Water sports', 'Winter sports', 'Ball games',
        'Martial arts', 'Racing sports', 'Baseball', 'Basketball',
        'Football / Rugby', 'Soccer', 'Tennis', 'Ice hockey / Hockey', 'Golf',
        'Wrestling / Sumo wrestling',
    ),
    (  # Drama / Entertainment
        'Animation', 'Drama', 'Stage / Concert', 'Variety', 'Soap opera',
        'Comedy', 'Children', 'Documentary', 'Interview', 'Talk',
        'Quiz / Puzzle', 'Game', 'Karaoke', 'Gamble',
    ),
    (  # News
        'News', 'Report', 'Politics', 'Economy / Finance / Industry', 'Stock',
        'Society', 'Region', 'Entertainments', 'Traffic', 'Weather',
        'International', 'Commentary / Review', 'Crime / Police', 'Bulletin',
    ),
    (  # Education / Culture
        'Natural sciences', 'Humanities', 'Social sciences',
        'Electronics / Computer', 'Environment / Energy / Space',
        'Politics / Economics / Law', 'Language', 'Art and design / Music',
        'Drama / Literature / Poetry', 'Ballet / Dance', 'Fashion / Beauty',
        'Medical science / Health / Sports', 'History', 'Religion',
    ),
    (  # Hobbies / Leisure / Living
        'Hobbies', 'Leisure', 'Living', 'How-to / Do it yourself',
        'Breeding of animals', 'Breeding of fishes',
        'Gardening / Kitchen garden', 'Tourism / Photo & Video',
        'Nature / Outdoor life', 'Health care / Exercise / Keep fit',
        'Motorcar / Motorcycle / Bicycle', 'Magic / Fortune-telling',
        'Cooking / Childbirth & child care', 'Shopping / Housing',
    ),
    (  # Others
        'Instruction', 'Communication', 'Advertisement', 'Court', 'Ceremony',
        'Party', 'Birthday', 'Anniversary', "For user's definition 0",
        "For user's definition 1", "For user's definition 2",
        "For user's definition 3", "For user's definition 4",
        "For user's definition 5",
    ),
)


def _genre(genre: int) -> Optional[str]:
    if genre == 0x7F:  # No information
        return None
    basic = genre >> 4
    category = genre & 0x0F
    if category >= 0x0E:
        return _GENRE_BASIC_CATEGORIES[basic]
    return (
        f'{_GENRE_BASIC_CATEGORIES[basic]}: '
        f'{_GENRE_CATEGORIES[basic][category]}'
    )


def decode_video_source_control(d: bytes) -> Decoded:
    cgms = (d[0] >> 6) & 0x03
    isr = (d[0] >> 4) & 0x03
    cmp = (d[0] >> 2) & 0x03
    ss = d[0] & 0x03
    display_mode = d[1] & 0x07
    bcsys = d[2] & 0x03
    genre = _genre(d[3] & 0x7F)

    decoded: Decoded = {
        'copy_generation': _CGMS[cgms],
        'rec_start': not ((d[1] >> 7) & 1),  # REC ST=0: start of recording
        'rec_mode': _REC_MODES[(d[1] >> 4) & 0x03],
        'both_fields': bool((d[2] >> 7) & 1),  # FF
        'first_field': bool((d[2] >> 6) & 1),  # FS
        'frame_change': bool((d[2] >> 5) & 1),  # FC
        'interlaced': bool((d[2] >> 4) & 1),  # IL
        'still_field': not ((d[2] >> 3) & 1),  # ST=0: fields simultaneous
        'still_camera': not ((d[2] >> 2) & 1),  # SC=0: still camera picture
    }
    if bcsys in _BROADCAST_SYSTEMS:
        decoded['broadcast_system'] = _BROADCAST_SYSTEMS[bcsys]
        if display_mode in _DISPLAY_MODES[bcsys]:
            decoded['display_mode'] = _DISPLAY_MODES[bcsys][display_mode]
    if isr in _ISR:
        decoded['input_source'] = _ISR[isr]
    if cmp in _CMP:
        decoded['compression'] = _CMP[cmp]
    if ss in _SS:
        decoded['source_situation'] = _SS[ss]
    if genre:
        decoded['genre_category'] = genre
    return decoded


# ---------------------------------------------------------------------------
# Camera packs (section 10)
# ---------------------------------------------------------------------------

_FOCUS_MODES = ('Automatic', 'Manual')
_AE_MODES = {
    0x00: 'Full automatic',
    0x01: 'Gain priority',
    0x02: 'Shutter priority',
    0x03: 'Iris priority',
    0x04: 'Manual',
}
_WB_MODES = {
    0x00: 'Automatic',
    0x01: 'Hold',
    0x02: 'One-push',
    0x03: 'Preset',
}
_WHITE_BALANCES = {
    0x00: 'Candle',
    0x01: 'Incandescent lamp',
    0x02: 'Fluorescent lamp (low colour temperature)',
    0x03: 'Fluorescent lamp (high colour temperature)',
    0x04: 'Sunlight',
    0x05: 'Cloudiness',
    0x06: 'Others',
}


def _decode_focus(byte: int, prefix: str, decoded: Decoded) -> None:
    """FCM | FOCUS(7), shared by CONSUMER CAMERA 1 and LENS. Focus position
    is M x 10^L cm, M being the upper 5 bits and L the lower 2."""
    if byte == _NO_INFO_BYTE:
        return
    decoded[f'{prefix}focus_mode'] = _FOCUS_MODES[byte >> 7]
    focus = byte & 0x7F
    if focus != 0x7F:
        decoded[f'{prefix}focus_position_cm'] = _mantissa_exponent(focus, 2)


def decode_consumer_camera_1(d: bytes) -> Decoded:
    """70h CONSUMER CAMERA 1 (10.1)"""
    iris = d[0] & 0x3F
    ae_mode = d[1] >> 4
    agc = d[1] & 0x0F
    wb_mode = d[2] >> 5
    white_balance = d[2] & 0x1F
    decoded: Decoded = {}
    if iris <= 0x3C:
        decoded['iris_fstop'] = round(2 ** (iris / 8), 2)
    elif iris == 0x3D:
        decoded['iris'] = 'Under F1.0'
    elif iris == 0x3E:
        decoded['iris'] = 'Closed'
    if ae_mode != 0x0F:
        decoded['auto_exposure_mode'] = _AE_MODES.get(ae_mode, 'Reserved')
    if agc != 0x0F:
        # The standard leaves the gain of each AGC step unspecified.
        decoded['agc_level'] = agc
    if wb_mode != 0x07:
        decoded['white_balance_mode'] = _WB_MODES.get(wb_mode, 'Reserved')
    if white_balance != 0x1F:
        decoded['white_balance'] = _WHITE_BALANCES.get(
            white_balance, 'Reserved'
        )
    _decode_focus(d[3], '', decoded)
    return decoded


def decode_consumer_camera_2(d: bytes) -> Decoded:
    """71h CONSUMER CAMERA 2 (10.2)"""
    decoded: Decoded = {}

    # Panning speeds are signed here: negative is opposite to the scanning
    # direction (VPD/HPD = 1). 30 lines and 124 pixels per field stand for
    # "more than 29" and "more than 122".
    if d[0] != _NO_INFO_BYTE:
        v_speed = d[0] & 0x1F
        if v_speed != 0x1F:
            sign = -1 if (d[0] >> 5) & 1 else 1
            decoded['v_panning_speed'] = sign * v_speed
    if d[1] != _NO_INFO_BYTE:
        decoded['image_stabilizer'] = not ((d[1] >> 7) & 1)  # IS=0: on
        h_speed = d[1] & 0x3F
        if h_speed != 0x3F:
            sign = -1 if (d[1] >> 6) & 1 else 1
            decoded['h_panning_speed'] = sign * 2 * h_speed

    if d[2] != _NO_INFO_BYTE:
        # 35 mm film equivalent: M x 10^L mm, M being the upper 7 bits
        decoded['focal_length_mm'] = _mantissa_exponent(d[2], 1)

    if d[3] != _NO_INFO_BYTE:
        decoded['electronic_zoom_enabled'] = not ((d[3] >> 7) & 1)  # ZEN
        e_zoom = d[3] & 0x7F
        if e_zoom == 0x7E:
            decoded['electronic_zoom'] = 8.0  # 8x or more
        elif e_zoom != 0x7F and (e_zoom & 0x0F) <= 9:
            decoded['electronic_zoom'] = (e_zoom >> 4) + (e_zoom & 0x0F) / 10
    return decoded


_IRIS_CONTROL = {0: 'Automatic', 1: 'One-push automatic', 2: 'Manual'}


def decode_lens(d: bytes) -> Decoded:
    """73h LENS (10.4)"""
    iris = d[1]
    extender = (d[3] >> 2) & 0x0F
    iris_control = d[3] & 0x03
    decoded: Decoded = {}
    _decode_focus(d[0], 'lens_', decoded)
    if iris == 0xFE:
        decoded['lens_iris'] = 'Closed'
    elif iris != _NO_INFO_BYTE:
        decoded['lens_iris_code'] = iris
        # F number = sqrt(2) ^ (IP / 16)
        decoded['lens_iris_fstop'] = round(2 ** (iris / 32), 2)
    if d[2] != _NO_INFO_BYTE:
        # M x 10^L, M being the upper 7 bits. The unit is printed as "m".
        decoded['lens_zoom'] = _mantissa_exponent(d[2], 1)
    if d[3] != _NO_INFO_BYTE:
        # EXTENDER has no "no information" code, so it's only taken from a
        # PC4 that isn't entirely filler.
        decoded['lens_extender_ratio'] = extender / 4
    if iris_control != 0x03:
        decoded['lens_iris_control'] = _IRIS_CONTROL[iris_control]
    return decoded


_CC_FILTERS = {
    0x08: '3200K to 3200K',
    0x09: '4300K to 3200K',
    0x0A: '5600K to 3200K',
    0x0C: '6300K to 3200K',
}


def decode_gain(d: bytes) -> Decoded:
    """74h GAIN (10.5)"""
    master = d[0] & 0x7F
    nd_filter = d[3] >> 4
    cc_filter = d[3] & 0x0F
    decoded: Decoded = {}
    if d[0] != _NO_INFO_BYTE:
        decoded['gain_mode'] = 'Manual' if (d[0] >> 7) & 1 else 'AGC'
    if master != 0x7F:
        decoded['master_gain_db'] = (master - 0x20) * 0.5
    if d[1] != _NO_INFO_BYTE:
        decoded['r_gain_db'] = round((d[1] - 0x80) * (6 / 128), 2)
    if d[2] != _NO_INFO_BYTE:
        decoded['b_gain_db'] = round((d[2] - 0x80) * (6 / 128), 2)
    if nd_filter != 0x0F:
        # Attenuation of 1 / 2^NF
        decoded['nd_filter_stops'] = nd_filter
    if cc_filter != 0x0F:
        decoded['cc_filter'] = _CC_FILTERS.get(cc_filter, 'Reserved')
    return decoded


def _decode_grb(
    d: bytes,
    labels: Tuple[str, str, str],
    preset_10: float,
    step_10: float,
    preset_8: float,
    step_8: float,
    offset: bool = True,
) -> Decoded:
    """Shared layout of the G/R/B camera packs: PC1-PC3 hold the G, R, B
    MSBs; PC4 = QF | 1 | B LSBs | R LSBs | G LSBs. QF=0 means 10-bit values,
    QF=1 means 8-bit values in PC1-PC3 only."""
    ten_bit = not ((d[3] >> 7) & 1)
    decoded: Decoded = {}
    for idx, label in enumerate(labels):
        if ten_bit:
            value = (d[idx] << 2) | ((d[3] >> (idx * 2)) & 0x03)
            if value == 0x3FF:
                continue
            center, preset, step = 0x200, preset_10, step_10
        else:
            value = d[idx]
            if value == _NO_INFO_BYTE:
                continue
            center, preset, step = 0x80, preset_8, step_8
        if offset:
            decoded[label] = round(preset + (value - center) * step, 6)
        else:
            decoded[label] = value
    return decoded


def decode_pedestal(d: bytes) -> Decoded:
    """75h PEDESTAL (10.6), in millivolts."""
    return _decode_grb(
        d, ('g_pedestal_mv', 'r_pedestal_mv', 'b_pedestal_mv'),
        preset_10=0.0, step_10=0.625, preset_8=0.0, step_8=2.5
    )


def decode_gamma(d: bytes) -> Decoded:
    """76h GAMMA (10.7), as exponents."""
    return _decode_grb(
        d, ('g_gamma', 'r_gamma', 'b_gamma'),
        preset_10=0.45, step_10=0.15 / 512, preset_8=0.45, step_8=0.15 / 128
    )


def decode_detail(d: bytes) -> Decoded:
    """77h DETAIL (10.8), as straight binary levels."""
    return _decode_grb(
        d, ('master_detail', 'h_detail', 'v_detail'),
        preset_10=0, step_10=0, preset_8=0, step_8=0, offset=False
    )


def _decode_shutter_speeds(
    d: bytes, consumer_key: str, upper_key: str, lower_key: str
) -> Decoded:
    """Shared by CAMERA PRESET and SHUTTER. The consumer form has PC1 = PC2 =
    FFh and a 15-bit shutter speed factor SPD with its LSBs in PC3 and MSBs
    in the lower 7 bits of PC4 (shutter speed = SPD horizontal periods). The
    professional form has the upper and lower line shutter speeds SSP1 and
    SSP2 in PC1 and PC2 (shutter speed = 1 / 2^SSP)."""
    decoded: Decoded = {}
    if d[0] == _NO_INFO_BYTE and d[1] == _NO_INFO_BYTE:
        speed = d[2] | ((d[3] & 0x7F) << 8)
        if 0 < speed < 0x7FFF:
            decoded[consumer_key] = speed
    else:
        if d[0] != _NO_INFO_BYTE:
            decoded[upper_key] = d[0]
        if d[1] != _NO_INFO_BYTE:
            decoded[lower_key] = d[1]
    return decoded


def decode_camera_preset(d: bytes) -> Decoded:
    """7Bh CAMERA PRESET (10.12)"""
    if d == b'\xff\xff\xff\xff':
        return {}
    decoded = _decode_shutter_speeds(
        d, 'preset_shutter_spd', 'preset_shutter_upper', 'preset_shutter_lower'
    )
    if not (d[3] >> 7) & 1:
        decoded['preset_has_text'] = True
    return decoded


def decode_flare(d: bytes) -> Decoded:
    """7Ch FLARE (10.13), in percent."""
    return _decode_grb(
        d, ('g_flare_pct', 'r_flare_pct', 'b_flare_pct'),
        preset_10=0.0, step_10=0.125, preset_8=0.0, step_8=0.5
    )


def decode_knee(d: bytes) -> Decoded:
    """7Eh KNEE (10.15)"""
    decoded: Decoded = {}
    if d[0] != _NO_INFO_BYTE:
        decoded['knee_point_mv'] = 700.0 + (d[0] - 0x80) * 2.5
    if d[1] != _NO_INFO_BYTE:
        # The spec gives the slope as 15 % at 80h with a 15 % step per LSB,
        # which can't be right (00h would be -1905 %), so the raw code is
        # exposed instead.
        decoded['knee_slope_code'] = d[1]
    return decoded


def decode_shutter(d: bytes) -> Decoded:
    """7Fh SHUTTER (10.16)"""
    if d == b'\xff\xff\xff\xff':
        return {}
    return _decode_shutter_speeds(
        d, 'shutter_spd', 'shutter_upper_line', 'shutter_lower_line'
    )


# Horizontal scanning period in seconds, by system, for converting consumer
# shutter speed factors (SPD) to seconds.
LINE_PERIODS = {
    '525/60': 1001 / 15750000,
    '625/50': 1 / 15625,
}


# ---------------------------------------------------------------------------
# 78h TEXT HEADER + 79h TEXT (10.9, 10.10)
# ---------------------------------------------------------------------------

TEXT_HEADER = 0x78
TEXT = 0x79
# TEXT TYPEs holding character strings. 8 (outline), 9 (full screen), Ch-Dh
# (fonts) and Eh (graphic) are not decoded.
TEXT_TYPES = {
    0x0: 'name',
    0x1: 'memo',
    0x2: 'station',
    0x3: 'model',
    0x4: 'lens',
    0x5: 'filter',
    0x6: 'operator',
}


def decode_texts(packs) -> Decoded:
    """Assembles TEXT HEADER + TEXT pack runs from a sequence of
    ``(header, payload)`` VAUX packs in recorded order.

    TEXT HEADER is PC1 = TDP LSBs, PC2 = TEXT TYPE(4) | OPN(3) | TDP MSB,
    PC3 = TEXT CODE. TDP is the number of TEXT packs that follow on tape.
    """
    decoded: Decoded = {}
    i = 0
    while i < len(packs):
        header, payload = packs[i]
        i += 1
        if header != TEXT_HEADER:
            continue
        text_pack_count = payload[0] | ((payload[1] & 0x01) << 8)
        text_type = TEXT_TYPES.get(payload[1] >> 4)
        raw = bytearray()
        while (
            text_pack_count > 0
            and i < len(packs)
            and packs[i][0] == TEXT
        ):
            raw.extend(packs[i][1])
            text_pack_count -= 1
            i += 1

        raw = raw.rstrip(b'\xff')
        if text_type is None or not raw:
            continue
        try:
            text = raw.decode('utf-8')
        except UnicodeDecodeError:
            text = raw.decode('latin-1')
        text = text.strip('\x00').strip()
        if text:
            decoded[f'text_{text_type}'] = text
    return decoded


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------

TITLE_TIME_CODE = 0x13
TITLE_BINARY_GROUP = 0x14
VAUX_SOURCE = 0x60

# 13h TITLE TIME CODE isn't listed as its decoding depends on other packs.
# See decode_timecode.
SUBCODE_DECODERS: Dict[int, Callable[[bytes], Decoded]] = {
    TITLE_BINARY_GROUP: decode_title_binary_group,
    0x62: decode_recording_date,
    0x63: decode_recording_time,
}

VAUX_DECODERS: Dict[int, Callable[[bytes], Decoded]] = {
    VAUX_SOURCE: decode_video_source,
    0x61: decode_video_source_control,
    0x62: decode_recording_date,
    0x63: decode_recording_time,
    0x64: decode_vaux_binary_group,
    0x70: decode_consumer_camera_1,
    0x71: decode_consumer_camera_2,
    0x73: decode_lens,
    0x74: decode_gain,
    0x75: decode_pedestal,
    0x76: decode_gamma,
    0x77: decode_detail,
    0x7B: decode_camera_preset,
    0x7C: decode_flare,
    0x7E: decode_knee,
    0x7F: decode_shutter,
}

# Only the AAUX recording timestamp is used, as a fallback for the VAUX one.
# AAUX source packs describe the audio rather than the video frame.
AAUX_DECODERS: Dict[int, Callable[[bytes], Decoded]] = {
    0x52: decode_recording_date,
    0x53: decode_recording_time,
}
