from collections.abc import Iterator, Mapping, Sequence
from functools import partial
from typing import Optional, Union

from vapoursynth import (
    ColorFamily,
    ColorRange,
    Error,
    FieldBased,
    VideoFormat,
    VideoFrame,
    VideoNode,
    core,
)

from vsfieldkit.types import Factor, FormatSpecifier, Resizer

FORMAT_INTRINSICS = (
    'color_family',
    'sample_type',
    'subsampling_w',
    'subsampling_h',
    'bits_per_sample'
)

VERTICAL_CENTER_CHROMA_LOCS = {
    None: 2,  # assume left, resample as topleft
    0: 2,     # left, resample as topleft
    1: 3      # center, resample as top
}


class CoreResizer:
    """Stands in for a core.resize function in defaults and other values
    created at import time, looking the function up on the current
    environment's core each time it's used.

    A function taken from core.resize keeps the core it was taken from, so one
    stored at import time would keep using the first core after a host such
    as a previewer or editor starts a script in a new environment.
    """

    def __init__(self, name: str):
        self.name = name

    def resolve(self):
        return getattr(core.resize, self.name)

    @property
    def plugin(self):
        return self.resolve().plugin

    def __call__(self, *args, **kwargs) -> VideoNode:
        return self.resolve()(*args, **kwargs)

    def __repr__(self) -> str:
        return f'core.resize.{self.name}'


def assume_bff(clip: VideoNode) -> VideoNode:
    """Returns a new clip where every frame is marked as interlaced in
    bottom-field-first order. Only changes metadata, does not adjust the clip
    content or re-arrange chroma samples.
    """
    return clip.std.SetFrameProp(
        prop='_FieldBased',
        intval=FieldBased.FIELD_BOTTOM.value
    )


def assume_tff(clip: VideoNode) -> VideoNode:
    """Returns a new clip where every frame is marked as interlaced in
    top-field-first order. Only changes metadata, does not adjust the clip
    content or re-arrange chroma samples.
    """
    return clip.std.SetFrameProp(
        prop='_FieldBased',
        intval=FieldBased.FIELD_TOP.value
    )


def assume_progressive(clip: VideoNode) -> VideoNode:
    """Returns a new clip where every frame is marked as progressive. Only
    changes metadata, does not adjust the clip content or re-arrange chroma
    samples.
    """
    return clip.std.SetFrameProp(
        prop='_FieldBased',
        intval=FieldBased.FIELD_PROGRESSIVE.value
    )


def assume_vertically_cosited_chroma(clip: VideoNode) -> VideoNode:
    def adjust_frame_chroma_loc(n: int, f: VideoFrame):
        chroma_loc = f.props.get('_ChromaLocation')
        if chroma_loc in VERTICAL_CENTER_CHROMA_LOCS:
            new_frame = f.copy()
            new_frame.props['_ChromaLocation'] = (
                VERTICAL_CENTER_CHROMA_LOCS[chroma_loc]
            )
            return new_frame
        return f

    return clip.std.ModifyFrame(
        clips=(clip,),
        selector=adjust_frame_chroma_loc
    )


def double(clip: VideoNode) -> VideoNode:
    """Returns a clip where each original frame is repeated once and plays at
    twice the speed so the played image matches the original in time.

    Not specific to interlacing or deinterlacing, but useful for comparing
    original interlaced pictures with frame-doubled content such as that
    from a bob or phosphor deinterlacer.
    """
    doubled_frames = core.std.Interleave(
        (clip, clip),
        modify_duration=True  # Should double fps, halve per-frame duration
    )
    return doubled_frames


def group_by_combed(
    clip: VideoNode
) -> Iterator[tuple[Union[bool, None], VideoNode]]:
    """Assuming the passed-in clip was processed by a filter that performs
    comb detection, this splits the clip into segments based on whether they
    are combed or not. The values it generates are True, False, or None if it
    was marked combed, not combed, or not marked as well as the segment of the
    clip."""
    last_combed: Optional[bool] = None
    last_change = 0
    for n, frame in enumerate(clip.frames()):
        is_combed = getattr(frame.props, '_Combed', None)
        if n == 0:
            last_combed = is_combed
        elif is_combed != last_combed:
            yield last_combed, clip[last_change:n]
            last_change = n
            last_combed = is_combed
    yield last_combed, clip[last_change:]


def group_by_field_order(
    clip: VideoNode
) -> Iterator[tuple[Union[FieldBased, None], VideoNode]]:
    """
    Generates field orders and clips from the passed in clip split up by
    changes in field order. Field order is expressed as a
    vapoursynth.FieldBased enumeration or None if field order is not
    applicable or not available."""
    last_order: Optional[int] = None
    last_change = 0
    for n, frame in enumerate(clip.frames()):
        frame_order = getattr(frame.props, '_FieldBased', None)
        if n == 0:
            last_order = frame_order
        elif frame_order != last_order:
            yield (
                None if last_order is None else FieldBased(last_order),
                clip[last_change:n]
            )
            last_change = n
            last_order = frame_order
    yield (
          None if last_order is None else FieldBased(last_order),
          clip[last_change:]
    )


def convert_format_if_needed(
    clip: VideoNode,
    kernel: Resizer = CoreResizer('Spline36'),
    format: Optional[VideoFormat] = None,
    dither_type='random',
    **format_or_resize_specs,
):
    existing_fmt_specs = {
        attr: getattr(clip.format, attr)
        for attr in FORMAT_INTRINSICS
    }

    target_fmt_specs = dict(existing_fmt_specs)
    if format:
        target_fmt_specs.update({
            attr: getattr(format, attr)
            for attr in FORMAT_INTRINSICS
        })
    target_fmt_specs.update({
        arg: value
        for arg, value in format_or_resize_specs.items()
        if arg in FORMAT_INTRINSICS
    })

    resize_args = {
        arg: value
        for arg, value in format_or_resize_specs.items()
        if arg not in FORMAT_INTRINSICS
    }
    if target_fmt_specs != existing_fmt_specs:
        resize_args['format'] = core.query_video_format(**target_fmt_specs).id

    if not resize_args:
        # No changes needed.
        return clip

    if (
        dither_type is not None
        and dither_type != 'none'
        and target_fmt_specs['bits_per_sample'] < 16
    ):
        resize_args['dither_type'] = dither_type

    return kernel(clip, **resize_args)


def black_clip_from_clip(clip, **blank_clip_args):
    """Creates a clip of black color in the same format as the passed in clip.
    Unlike BlankClip, this takes the passed in clip's color range into account
    by rendering the first frame.
    """
    bit_depth = clip.format.bits_per_sample
    is_integer = (clip.format.sample_type == 0)
    color_range = clip.get_frame(0).props.get('_ColorRange')

    black_planes = []
    # Luma Plane
    if is_integer and color_range == ColorRange.RANGE_LIMITED:
        floor_multiplier = (2 ** bit_depth) / 256
        limited_black = 16 * floor_multiplier
        black_planes.append(limited_black)
    else:
        black_planes.append(0)
    # First Chroma Plane
    if clip.format.color_family == ColorFamily.YUV:
        black_planes.append((1 << (bit_depth - 1)) if is_integer else 0.5)
    # Fill to rest of the planes
    black_planes += (
        [black_planes[-1]]
        * (clip.format.num_planes - len(black_planes))
    )

    return clip.std.BlankClip(color=black_planes, **blank_clip_args)


def brighten(clip: VideoNode, factor: Factor):
    """Increases intensity across all colors.
    This may not map 1:1 with an H′S′V′ family V′ increase.
    With Y′CbCr, only increases Y′.

    Note this increase ignores the clip's OETF (transfer characteristic)
    so the factor is applied as if the values are linear light levels.
    """
    format: VideoFormat = clip.format
    is_integer = (format.sample_type == 0)
    color_range = clip.get_frame(0).props.get('_ColorRange')

    if is_integer:
        if color_range == ColorRange.RANGE_LIMITED:
            ceiling_multiplier = (2 ** format.bits_per_sample) / 256
            max_val = 235 * ceiling_multiplier
        else:
            max_val = (2 ** format.bits_per_sample) - 1
    else:
        max_val = 1.0

    plane_expr = f'x {float(factor)} * {max_val} min'
    expr: tuple[str, ...]
    if format.color_family == ColorFamily.YUV:
        expr = (plane_expr, '')
    else:
        expr = (plane_expr,)

    return clip.std.Expr(expr)


def format_from_specifier(specifier: FormatSpecifier) -> VideoFormat:
    if isinstance(specifier, VideoFormat):
        return specifier
    elif isinstance(specifier, VideoNode):
        return specifier.format
    return core.get_video_format(specifier)


def require_plugins(
    *plugins: tuple[str, str]
):
    missing = []
    for plugin_namespace, plugin_name in plugins:
        if not hasattr(core, plugin_namespace):
            missing.append(f'{plugin_namespace} ({plugin_name})')
    if missing:
        raise Error(f'Missing required plugin(s): {",".join(missing)}')


def require_one_of(
    *plugins: tuple[str, str]
):
    missing = []
    for plugin_namespace, plugin_name in plugins:
        if hasattr(core, plugin_namespace):
            break
        else:
            missing.append(f'{plugin_namespace} ({plugin_name})')
    else:
        raise Error(
            f'Requires any one of these plugins: {",".join(missing)}'
        )


def shift_chroma_to_luma_sited(
    clip: VideoNode,
    tff: bool,
    kernel: Resizer,
    dither_type: Optional[str] = 'random'
) -> VideoNode:
    """Takes a clip marked as having vertically centered chroma and
    assumes that the chroma samples are centered BETWEEN luma samples
    from a prior subsampled state. Establishes new chroma samples that
    resemble the same content but relative from the luma sample
    locations. The _ChromaLocation property will be corrected to
    one that makes more sense (e.g. topleft instead of left).
    """
    if clip.format.color_family != ColorFamily.YUV:
        return clip

    def shift_centered_chroma(
        n: int,
        f: VideoFrame,
        plane_fields: VideoNode,
        field_shifts: Mapping[Optional[int], VideoNode]
    ):
        props = f.props
        if props.get('_ChromaLocation') in VERTICAL_CENTER_CHROMA_LOCS:
            return field_shifts[props.get('_Field')]
        else:
            # Assume was already vertically co-sited
            return plane_fields

    y, cb, cr = clip.std.SplitPlanes()
    shifted_planes = [y]
    for plane in cb, cr:
        plane_fields = plane.std.SeparateFields(tff=tff)
        shifted_as_top = kernel(
            plane_fields,
            src_top=-1 / 4,
            dither_type=dither_type
        )
        shifted_as_bottom = kernel(
            plane_fields,
            src_top=1 / 4,
            dither_type=dither_type
        )
        field_shifts = {
            None: shifted_as_top if tff else shifted_as_bottom,
            0: shifted_as_bottom,
            1: shifted_as_top
        }

        shifted_plane_fields = plane_fields.std.FrameEval(
            eval=partial(
                shift_centered_chroma,
                plane_fields=plane_fields,
                field_shifts=field_shifts
            ),
            prop_src=(plane_fields,),
            clip_src=(plane_fields, shifted_as_top, shifted_as_bottom)
        )
        shifted_planes.append(
            shifted_plane_fields.std.DoubleWeave()[::2]
        )
    shifted = core.std.ShufflePlanes(
        clips=shifted_planes,
        planes=(0, 0, 0),
        colorfamily=ColorFamily.YUV
    )

    def revise_frame_props(n: int, f: VideoFrame):
        props = f.props
        corrected_f = f.copy()
        if '_ChromaLocation' in props:
            corrected_f.props['_ChromaLocation'] = (
                VERTICAL_CENTER_CHROMA_LOCS.get(
                    props['_ChromaLocation'],
                    props['_ChromaLocation']
                )
            )
            return corrected_f
        return f

    shifted = shifted.std.ModifyFrame(
        clips=(shifted,),
        selector=revise_frame_props
    )

    return shifted


def annotate_bobbed_fields(
    clip: VideoNode,
    original_clip: VideoNode,
    prop: str = 'OriginalField',
    tff: Optional[bool] = None
) -> VideoNode:
    """Adds a property to frames of a bobbed clip to indicate what
    original field position was used to derive the new frame."""
    assert len(clip) == len(original_clip) * 2

    def annotate_frame(n: int, f: Sequence[VideoFrame]):
        bobbed_frame, original_frame = f
        field_based = original_frame.props.get('_FieldBased')
        # Read the way VapourSynth's filters read it, so the annotation
        # matches the order they bobbed in: only an int counts, and of an
        # array only the first element.
        if isinstance(field_based, (list, tuple)):
            field_based = field_based[0] if field_based else None
        if not isinstance(field_based, int):
            field_based = None
        if field_based == FieldBased.FIELD_TOP:
            tff_int = 1
        elif field_based == FieldBased.FIELD_BOTTOM:
            tff_int = 0
        elif tff is None:
            raise Error(
                'Could not determine field order and tff argument not '
                'supplied.'
            )
        else:
            tff_int = int(bool(tff))

        annotated_frame = bobbed_frame.copy()
        annotated_frame.props[prop] = (n & 1) ^ tff_int
        return annotated_frame

    return clip.std.ModifyFrame(
        clips=(clip, double(original_clip)),
        selector=annotate_frame
    )


# CopyFrameProps takes props from VapourSynth R66. std is part of the core
# library, so whether it does can't change between environments.
_NATIVE_SPECIFIC_PROP_COPY = 'props:' in core.std.CopyFrameProps.signature


def copy_specific_frame_props(
    clip: VideoNode,
    prop_src: VideoNode,
    props: Sequence[str]
):
    """Copies the given properties from each frame of prop_src to the same
    frame of clip, deleting any that frame of prop_src doesn't have."""
    if not props:
        return clip

    if _NATIVE_SPECIFIC_PROP_COPY:
        return clip.std.CopyFrameProps(prop_src, props=tuple(props))

    def copy(n: int, f: Sequence[VideoFrame]):
        original_frame, prop_src_frame = f
        new_frame = original_frame.copy()
        for prop in props:
            if prop in prop_src_frame.props:
                new_frame.props[prop] = prop_src_frame.props[prop]
            elif prop in new_frame.props:
                del new_frame.props[prop]
        return new_frame

    return clip.std.ModifyFrame(clips=(clip, prop_src), selector=copy)
