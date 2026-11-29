"""Decorating clips with frame properties from DV DIF metadata."""
import os
from typing import Any, Dict, Optional
from warnings import warn

import vapoursynth
from vapoursynth import (MATRIX_BT470_BG, MATRIX_ST170_M, PRIMARIES_BT470_BG,
                         PRIMARIES_ST170_M, TRANSFER_BT601, Error, VideoFrame,
                         VideoNode)

from vsfieldkit.dv import packs
from vsfieldkit.dv.dif import (DVFile, FramePacks, PathType, dct_mode_census,
                               parse_frame)

# Internal metadata key -> (frame property name, property type)
PROPERTIES = {
    # Title time code (subcode 13h) and its user bits (14h)
    'timecode': ('DVTimecode', str),
    'timecode_frames': ('DVTimecodeFrames', int),
    'drop_frame': ('DVDropFrame', int),
    'timecode_color_frame': ('DVTimecodeColorFrame', int),
    'timecode_discontinuity': ('DVTimecodeDiscontinuity', int),
    'binary_groups': ('DVBinaryGroups', str),
    # VAUX BINARY GROUP (64h): REC TIME user bits
    'rec_binary_groups': ('DVRecordingBinaryGroups', str),
    'acquisition_rate': ('DVAcquisitionRate', int),
    'pulldown_slot': ('DVPulldownSlot', int),
    'advanced_pulldown': ('DVAdvancedPulldown', int),
    # Recording date / time
    'rec_date': ('DVRecordingDate', str),
    'rec_time': ('DVRecordingTime', str),
    'rec_time_frames': ('DVRecordingTimeFrames', int),
    'rec_weekday': ('DVRecordingWeekday', str),
    'rec_timezone_offset_min': ('DVRecordingTZOffset', int),
    'rec_daylight_saving': ('DVRecordingDST', int),
    # VAUX SOURCE (60h)
    'source': ('DVSource', str),
    'system': ('DVSystem', str),
    'color': ('DVColor', int),
    'tv_channel': ('DVTVChannel', int),
    'color_frame_id': ('DVColorFrameID', int),
    # VAUX SOURCE CONTROL (61h)
    'copy_generation': ('DVCopyGeneration', str),
    'input_source': ('DVInputSource', str),
    'compression': ('DVCompression', str),
    'source_situation': ('DVSourceSituation', str),
    'rec_start': ('DVRecordingStart', int),
    'rec_mode': ('DVRecordingMode', str),
    'display_mode': ('DVDisplayMode', str),
    'both_fields': ('DVBothFields', int),
    'first_field': ('DVFirstField', int),
    'frame_change': ('DVFrameChange', int),
    'interlaced': ('DVInterlaced', int),
    'still_field': ('DVStillField', int),
    'still_camera': ('DVStillCamera', int),
    'broadcast_system': ('DVBroadcastSystem', str),
    'genre_category': ('DVGenre', str),
    # CONSUMER CAMERA 1 (70h)
    'iris_fstop': ('DVIrisFStop', float),
    'iris': ('DVIris', str),
    'auto_exposure_mode': ('DVAutoExposure', str),
    'agc_level': ('DVAGCLevel', int),
    'white_balance_mode': ('DVWhiteBalance', str),
    'white_balance': ('DVWhiteBalanceLighting', str),
    'focus_mode': ('DVFocusMode', str),
    'focus_position_cm': ('DVFocusPositionCM', int),
    # CONSUMER CAMERA 2 (71h)
    'v_panning_speed': ('DVVerticalPanningSpeed', int),
    'h_panning_speed': ('DVHorizontalPanningSpeed', int),
    'image_stabilizer': ('DVImageStabilizer', int),
    'focal_length_mm': ('DVFocalLengthMM', int),
    'electronic_zoom_enabled': ('DVElectronicZoomEnabled', int),
    'electronic_zoom': ('DVElectronicZoomFactor', float),
    # LENS (73h)
    'lens_focus_mode': ('DVLensFocusMode', str),
    'lens_focus_position_cm': ('DVLensFocusPositionCM', int),
    'lens_iris': ('DVLensIris', str),
    'lens_iris_code': ('DVLensIrisCode', int),
    'lens_iris_fstop': ('DVLensIrisFStop', float),
    'lens_zoom': ('DVLensZoom', int),
    'lens_extender_ratio': ('DVLensExtenderRatio', float),
    'lens_iris_control': ('DVLensIrisControl', str),
    # GAIN (74h)
    'gain_mode': ('DVGainMode', str),
    'master_gain_db': ('DVMasterGainDB', float),
    'r_gain_db': ('DVRGainDB', float),
    'b_gain_db': ('DVBGainDB', float),
    'nd_filter_stops': ('DVNDFilterStops', int),
    'cc_filter': ('DVCCFilter', str),
    # PEDESTAL (75h)
    'g_pedestal_mv': ('DVGPedestalMV', float),
    'r_pedestal_mv': ('DVRPedestalMV', float),
    'b_pedestal_mv': ('DVBPedestalMV', float),
    # GAMMA (76h)
    'g_gamma': ('DVGGamma', float),
    'r_gamma': ('DVRGamma', float),
    'b_gamma': ('DVBGamma', float),
    # DETAIL (77h)
    'master_detail': ('DVMasterDetail', int),
    'h_detail': ('DVHDetail', int),
    'v_detail': ('DVVDetail', int),
    # CAMERA PRESET (7Bh)
    'preset_shutter_spd': ('DVPresetShutterSPD', int),
    'preset_shutter_upper': ('DVPresetShutterUpper', int),
    'preset_shutter_lower': ('DVPresetShutterLower', int),
    'preset_has_text': ('DVPresetHasText', int),
    # FLARE (7Ch)
    'g_flare_pct': ('DVGFlarePct', float),
    'r_flare_pct': ('DVRFlarePct', float),
    'b_flare_pct': ('DVBFlarePct', float),
    # KNEE (7Eh)
    'knee_point_mv': ('DVKneePointMV', float),
    'knee_slope_code': ('DVKneeSlopeCode', int),
    # SHUTTER (7Fh)
    'shutter_spd': ('DVShutterSPD', int),
    'shutter_speed_s': ('DVShutterSpeed', float),
    'shutter_upper_line': ('DVShutterUpperLine', int),
    'shutter_lower_line': ('DVShutterLowerLine', int),
    # TEXT HEADER + TEXT (78h + 79h)
    'text_name': ('DVCameraName', str),
    'text_memo': ('DVCameraMemo', str),
    'text_station': ('DVCameraStation', str),
    'text_model': ('DVCameraModel', str),
    'text_lens': ('DVCameraLens', str),
    'text_filter': ('DVCameraFilter', str),
    'text_operator': ('DVCameraOperator', str),
    # DCT mode census of the compressed video
    'frame_dct_blocks': ('DVFrameDCTBlocks', int),
    'field_dct_blocks': ('DVFieldDCTBlocks', int),
}

ALL_PROPERTY_NAMES = tuple(name for name, _ in PROPERTIES.values())

# DV doesn't signal colorimetry. It's implied by IEC 61834's use of
# ITU-R BT.601 Y'CbCr and the television system the DV system belongs to.
SYSTEM_COLORIMETRY = {
    '525/60': {
        '_Matrix': MATRIX_ST170_M,
        '_Primaries': PRIMARIES_ST170_M,
        '_Transfer': TRANSFER_BT601,
    },
    '625/50': {
        '_Matrix': MATRIX_BT470_BG,
        '_Primaries': PRIMARIES_BT470_BG,
        '_Transfer': TRANSFER_BT601,
    },
}
_UNSPECIFIED = 2  # Same value for _Matrix, _Primaries, and _Transfer.
if hasattr(vapoursynth, 'Range'):
    # VapourSynth R74+: _Range, where limited is 0.
    _RANGE_PROP, _RANGE_LIMITED = (
        '_Range',
        vapoursynth.Range.RANGE_LIMITED
    )
else:
    # Older: _ColorRange, where limited is 1.
    _RANGE_PROP, _RANGE_LIMITED = (
        '_ColorRange',
        vapoursynth.ColorRange.RANGE_LIMITED
    )


NO_INFO_PAYLOAD = b'\xff\xff\xff\xff'


def decode_frame_metadata(frame_packs: FramePacks) -> Dict[str, Any]:
    """Decodes a frame's packs into a dict of internal metadata keys.

    Lower-priority sources are applied first so higher-priority ones override
    shared keys: AAUX recording date/time is only a fallback for the VAUX
    equivalents.

    The title time code is decoded with the field rate from the VAUX SOURCE
    pack (drop frame is left unknown without one) and with whether a TITLE
    BINARY GROUP pack is recorded, which changes the meaning of its flags.
    """
    record: Dict[str, Any] = {}
    source_pack = frame_packs.vaux.get(packs.VAUX_SOURCE)
    field_rate = (
        packs.field_rate(source_pack)
        if source_pack and source_pack != NO_INFO_PAYLOAD else None
    )
    for area_packs, decoders in (
        (frame_packs.aaux, packs.AAUX_DECODERS),
        (frame_packs.subcode, packs.SUBCODE_DECODERS),
        (frame_packs.vaux, packs.VAUX_DECODERS),
    ):
        for header, payload in area_packs.items():
            decoder = decoders.get(header)
            # An all-1s payload means the pack carries no information.
            if decoder and payload != NO_INFO_PAYLOAD:
                decoded = decoder(payload)
                rec_time_frames = decoded.get('rec_time_frames', 0)
                if field_rate == 50 and rec_time_frames >= 25:
                    # Not a valid frame number at 25 frames per second, so
                    # an earlier valid recording time (e.g. from AAUX) is
                    # kept instead.
                    continue
                # A recording date or time replaces an earlier one (e.g.
                # from AAUX) entirely, so fields aren't mixed between them.
                if 'rec_time' in decoded:
                    record.pop('rec_time_frames', None)
                if 'rec_date' in decoded:
                    for key in ('rec_weekday', 'rec_timezone_offset_min',
                                'rec_daylight_saving'):
                        record.pop(key, None)
                record.update(decoded)
    record.update(packs.decode_texts(frame_packs.vaux_sequence))

    timecode_pack = frame_packs.subcode.get(packs.TITLE_TIME_CODE)
    if timecode_pack is not None and timecode_pack != NO_INFO_PAYLOAD:
        record.update(packs.decode_timecode(
            timecode_pack,
            field_rate=field_rate,
            binary_group_recorded=(
                frame_packs.subcode.get(packs.TITLE_BINARY_GROUP)
                not in (None, NO_INFO_PAYLOAD)
            ),
        ))

    system = record.get('system')
    line_period = packs.LINE_PERIODS.get(system) if system else None
    if line_period and 'shutter_spd' in record:
        record['shutter_speed_s'] = record['shutter_spd'] * line_period
    return record


def _property_value(value: Any, prop_type: type):
    if prop_type is str and isinstance(value, (list, tuple)):
        return ','.join(str(v) for v in value)
    return prop_type(value)


def annotate_dv_metadata(
    clip: VideoNode,
    dv_path: PathType,
    *,
    strict: bool = False,
    colorimetry: bool = True,
) -> VideoNode:
    """Returns the clip with frame properties describing the DV metadata
    (time code, user bits, recording date/time, source control flags, camera
    settings) recorded in the DIF stream of the corresponding frame of the
    original DV file.

    The clip is expected to be a frame-accurate decode of ``dv_path``, as
    produced by source plugins like BestSource or FFMS2. The DV file can be
    raw DV/DIF, DV-AVI (type 1 or 2), or QuickTime with a DV track.
    Metadata is read lazily, frame by frame, as frames are requested; only
    frame locations are found up front.

    If ``colorimetry`` is true, standard colorimetry properties implied by
    the DV system are set where the source left them unset or unspecified.
    """
    try:
        dv_file = DVFile(dv_path)
    except (OSError, ValueError) as error:
        raise Error(f'Could not read DV file: {error}') from error

    if dv_file.video_streams_skipped:
        warn(
            f'DV video was found in video stream '
            f'{dv_file.video_streams_skipped + 1} of {os.fspath(dv_path)!r}, '
            f'after earlier video streams that aren\'t DV. Make sure the clip '
            f'was decoded from the same stream.'
        )
    if dv_file.num_frames != clip.num_frames:
        message = (
            f'DV file has {dv_file.num_frames} frames but clip has '
            f'{clip.num_frames}. Metadata may be misaligned. '
            + (
                f'The file has {dv_file.skipped_chunks} video chunks that are '
                f'empty, truncated or of an unrecognized type (e.g. dropped '
                f'frames), which are skipped here but may be decoded as '
                f'frames by source plugins. '
                if dv_file.skipped_chunks else ''
            ) +
            f'dv_path={os.fspath(dv_path)!r}'
        )
        if strict:
            dv_file.close()
            raise Error(message)
        warn(message)

    def annotate_frame(n: int, f: VideoFrame) -> VideoFrame:
        annotated = f.copy()
        props = annotated.props
        for name in ALL_PROPERTY_NAMES:
            if name in props:
                del props[name]
        default_system = '625/50' if dv_file.is_625_50 else '525/60'
        if n >= dv_file.num_frames:
            if colorimetry:
                _set_implied_colorimetry(props, default_system)
            return annotated
        dif_frame = dv_file.read_frame(n)
        record = decode_frame_metadata(parse_frame(dif_frame))
        record['frame_dct_blocks'], record['field_dct_blocks'] = (
            dct_mode_census(dif_frame)
        )
        for key, value in record.items():
            mapping = PROPERTIES.get(key)
            if mapping:
                prop_name, prop_type = mapping
                props[prop_name] = _property_value(value, prop_type)
        if colorimetry:
            _set_implied_colorimetry(
                props,
                record.get('system') or default_system
            )
        return annotated

    return clip.std.ModifyFrame(clips=(clip,), selector=annotate_frame)


def _set_implied_colorimetry(props, system: str) -> None:
    implied = SYSTEM_COLORIMETRY.get(system)
    if not implied:
        return
    for prop, value in implied.items():
        if props.get(prop, _UNSPECIFIED) == _UNSPECIFIED:
            props[prop] = value
    if '_Range' not in props and '_ColorRange' not in props:
        props[_RANGE_PROP] = _RANGE_LIMITED


def reported_pulldown_slot(props, cycle_length: int) -> Optional[int]:
    """The pulldown slot a DV frame's metadata claims for itself in a 5-frame
    cycle, the only cycle length 24p DV camcorders signal: the
    DVPulldownSlot user bits if present, otherwise the time code frame
    number mod 5 per their convention (A frame on non-drop-frame time codes
    ending in 0 or 5). The time code is only used when it's known to be
    non-drop-frame. Other cycle lengths have no signaled slot."""
    if cycle_length != 5:
        return None
    slot = props.get('DVPulldownSlot')
    if slot is not None:
        return int(slot)
    if (
        'DVTimecodeFrames' in props
        and props.get('DVDropFrame') == 0
    ):
        return int(props['DVTimecodeFrames']) % 5
    return None
