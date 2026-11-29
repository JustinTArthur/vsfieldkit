"""Inverse telecine for DV camcorder 24p-over-60i recordings."""
from fractions import Fraction
from typing import Dict, FrozenSet, List, Optional, Sequence, Tuple, Union
from warnings import warn

from vapoursynth import Error, FieldBased, VideoFrame, VideoNode, core

from vsfieldkit.dv.metadata import reported_pulldown_slot
from vsfieldkit.interlacing import _pulldown_pattern_to_field_offsets
from vsfieldkit.types import PulldownPattern

# How many leading frames to inspect for cadence metadata when inferring the
# clip's starting position in the pulldown cycle. Capture starts are often
# missing metadata or in dropout-concealment regions.
CYCLE_INFERENCE_FRAMES = 150

# Patterns considered when detecting the pulldown from the DCT mode census.
DETECTION_CANDIDATES = (
    PulldownPattern.NTSC_FILM_PULLDOWN,
    PulldownPattern.ADVANCED_PULLDOWN,
)
# Frames sampled for detection: runs spread evenly across the clip.
DETECTION_RUNS = 10
DETECTION_RUN_LENGTH = 30
# Split frames must average at least this many field DCT blocks...
DETECTION_MIN_SPLIT_FIELD_BLOCKS = 10
# ...and clean frames at most this fraction of the split frames' amount.
DETECTION_MAX_CLEAN_RATIO = 0.25
# Peak mean field DCT blocks before field DCT that fits a supplied pattern
# nowhere is warned about. Twice the detection minimum, as short clips with
# motion just above that minimum can fail to fit by chance.
FIT_WARNING_MIN_FIELD_BLOCKS = 2 * DETECTION_MIN_SPLIT_FIELD_BLOCKS


def _pattern_parts(
    pulldown_pattern: Union[str, PulldownPattern]
) -> List[int]:
    """Field counts of a pattern, or an empty list if it isn't well formed
    (colon-separated ASCII digits, surrounding whitespace allowed)."""
    if isinstance(pulldown_pattern, PulldownPattern):
        pulldown_pattern = pulldown_pattern.value
    if not isinstance(pulldown_pattern, str):
        return []
    parts = [part.strip() for part in pulldown_pattern.strip().split(':')]
    if not all(part and set(part) <= set('0123456789') for part in parts):
        return []
    field_counts = [int(part) for part in parts]
    if sum(field_counts) % 2:
        # Abbreviated pattern. Repeat so the cycle ends on a whole frame.
        field_counts *= 2
    # Reduce repeats to the shortest cycle ending on a whole frame, so e.g.
    # "2:3", "2:3:2:3" and "2:3:2:3:2:3:2:3" are all "2:3:2:3".
    length = len(field_counts)
    for period in range(1, length + 1):
        cycle = field_counts[:period]
        if (
            length % period == 0
            and sum(cycle) % 2 == 0
            and cycle * (length // period) == field_counts
        ):
            return cycle
    return field_counts


def _pattern_name(pulldown_pattern: Union[str, PulldownPattern]) -> str:
    """Name of a pattern, e.g. for DVPulldownPattern: the value of the
    PulldownPattern member with the same cadence if there is one, otherwise
    its shortest whole-cycle spelling."""
    canonical = _canonical_pattern(pulldown_pattern)
    for member in PulldownPattern:
        if _canonical_pattern(member) == canonical:
            return member.value
    return ':'.join(str(part) for part in canonical)


def _canonical_pattern(
    pulldown_pattern: Union[str, PulldownPattern]
) -> Tuple[int, ...]:
    """A key equal for patterns that describe the same cadence, however
    they're spelled (e.g. "2:3", "2:3:2:3" and "2:3:2:3:2:3:2:3")."""
    return tuple(_pattern_parts(pulldown_pattern))


def _pattern_field_offsets(
    pulldown_pattern: Union[str, PulldownPattern]
) -> Tuple[int, Sequence[int]]:
    """Number of progressive frames in a whole cycle of the pattern, and the
    source field offset of each interlaced field in the cycle."""
    pattern_parts = _pattern_parts(pulldown_pattern)
    if not pattern_parts or min(pattern_parts) < 1:
        raise Error(
            f'Invalid pulldown pattern {pulldown_pattern!r}. Expected field '
            f'counts separated by colons, e.g. "2:3:3:2".'
        )
    return (
        len(pattern_parts),
        _pulldown_pattern_to_field_offsets(pattern_parts)
    )


def pulldown_split_frames(
    pulldown_pattern: Union[str, PulldownPattern]
) -> Tuple[int, FrozenSet[int]]:
    """Number of interlaced frames in a cycle of the pattern and the
    positions of those whose two fields come from different progressive
    frames."""
    _, field_offsets = _pattern_field_offsets(pulldown_pattern)
    cycle_length = len(field_offsets) // 2
    split = frozenset(
        position for position in range(cycle_length)
        if field_offsets[position * 2] // 2
        != field_offsets[position * 2 + 1] // 2
    )
    return cycle_length, split


def pulldown_field_routes(
    pulldown_pattern: Union[str, PulldownPattern],
    tff: bool
) -> Tuple[int, List[Tuple[int, int]]]:
    """For a pulldown pattern, determines which interlaced frames in a
    cycle should supply the top and bottom fields of each original
    progressive frame.

    Returns the number of interlaced frames in a cycle and a list of
    ``(top_field_frame, bottom_field_frame)`` positions per progressive frame
    in the cycle.

    Where a progressive frame's fields exist together in one interlaced frame
    (a clean frame), that frame is preferred, even if one of its fields is a
    repeat. DV camcorders code those frames as progressive pairs, so the
    frame comes through untouched. Otherwise, the closest pair of fields is
    woven.
    """
    progressive_cycle_length, field_offsets = _pattern_field_offsets(
        pulldown_pattern
    )
    interlaced_cycle_length = len(field_offsets) // 2

    routes = []
    for progressive_frame in range(progressive_cycle_length):
        # Output field position parity matches source field parity: even
        # positions are first fields, odd positions are second fields.
        first_field_positions = [
            position for position, offset in enumerate(field_offsets)
            if offset == progressive_frame * 2
        ]
        second_field_positions = [
            position for position, offset in enumerate(field_offsets)
            if offset == progressive_frame * 2 + 1
        ]
        if not first_field_positions or not second_field_positions:
            raise Error(
                f'Pulldown pattern {pulldown_pattern!r} doesn\'t keep both '
                f'fields of every original frame.'
            )
        first_frame, second_frame = min(
            (
                (first // 2, second // 2)
                for first in first_field_positions
                for second in second_field_positions
            ),
            key=lambda frames: (abs(frames[0] - frames[1]), min(frames))
        )
        if tff:
            routes.append((first_frame, second_frame))
        else:
            routes.append((second_frame, first_frame))
    return interlaced_cycle_length, routes


# Spellings of the 5-frame cadences whose cycle starts at the A frame, which
# is how 24p DV camcorders number their pulldown slots (slot 0 = A frame).
CAMERA_CADENCES = ('2:3:2:3', '2:3:3:2')
CAMERA_CYCLE_LENGTH = 5


def _film_boundaries(pulldown_pattern) -> Tuple[int, FrozenSet[int]]:
    """Field count of a pattern's cycle and the field positions where a new
    original frame begins."""
    _, field_offsets = _pattern_field_offsets(pulldown_pattern)
    films = [offset // 2 for offset in field_offsets]
    return len(films), frozenset(
        position for position in range(len(films))
        if position == 0 or films[position] != films[position - 1]
    )


def _slot_rotation(
    pulldown_pattern: Union[str, PulldownPattern]
) -> Optional[int]:
    """How many interlaced frames a pattern's cycle positions are behind the
    camcorder slot numbering (slot = position + rotation, mod 5), or None if
    the pattern isn't a 24p camcorder cadence. E.g. 0 for "2:3:2:3", 1 for
    "3:2:3:2", which starts at the camcorder's B frame."""
    fields, boundaries = _film_boundaries(pulldown_pattern)
    if fields != 2 * CAMERA_CYCLE_LENGTH:
        return None
    for cadence in CAMERA_CADENCES:
        _, camera_boundaries = _film_boundaries(cadence)
        for rotation in range(CAMERA_CYCLE_LENGTH):
            shifted = frozenset(
                (position + 2 * rotation) % fields for position in boundaries
            )
            if shifted == camera_boundaries:
                return rotation
    return None


def _camera_slot_phase(clip: VideoNode) -> Optional[int]:
    """The camcorder slot of the clip's first frame, from DV metadata in the
    first frames of the clip. Requires two consecutive frames reporting
    consecutive slots, so frozen metadata (e.g. in dropout concealment)
    isn't trusted. A pair from the camcorder's user bits (DVPulldownSlot)
    is preferred over one from time code, which may not be locked to the
    cadence."""
    previous_user, previous_time_code = None, None
    time_code_phase = None
    for n in range(min(CYCLE_INFERENCE_FRAMES, clip.num_frames)):
        with clip.get_frame(n) as frame:
            props = frame.props
            user_slot = props.get('DVPulldownSlot')
            time_code_slot = reported_pulldown_slot(
                {
                    key: props[key]
                    for key in ('DVTimecodeFrames', 'DVDropFrame')
                    if key in props
                },
                CAMERA_CYCLE_LENGTH
            )
        for from_user_bits, slot, previous in (
            (True, user_slot, previous_user),
            (False, time_code_slot, previous_time_code),
        ):
            if (
                slot is not None
                and previous is not None
                and slot == (previous + 1) % CAMERA_CYCLE_LENGTH
            ):
                phase = (slot - n) % CAMERA_CYCLE_LENGTH
                if from_user_bits:
                    return phase
                if time_code_phase is None:
                    time_code_phase = phase
        previous_user, previous_time_code = user_slot, time_code_slot
    return time_code_phase


def _metadata_position(
    pulldown_pattern: Union[str, PulldownPattern],
    camera_phase: Optional[int]
) -> Optional[int]:
    """Cycle position of the clip's first frame in the given pattern's
    spelling, from the camcorder slot of its first frame
    (see _camera_slot_phase), or None if unknown."""
    rotation = _slot_rotation(pulldown_pattern)
    if rotation is None or camera_phase is None:
        return None
    return (camera_phase - rotation) % CAMERA_CYCLE_LENGTH


def _sampled_frame_numbers(num_frames: int) -> Sequence[int]:
    """Frame numbers in runs spread evenly across a clip, or every frame of
    a short clip."""
    if num_frames <= DETECTION_RUNS * DETECTION_RUN_LENGTH:
        return range(num_frames)
    return sorted({
        n
        for run in range(DETECTION_RUNS)
        for n in range(
            (run * num_frames) // DETECTION_RUNS,
            (run * num_frames) // DETECTION_RUNS + DETECTION_RUN_LENGTH
        )
    })


def _field_dct_means(
    clip: VideoNode,
    cycle_lengths: Sequence[int]
) -> Dict[int, List[Optional[float]]]:
    """Mean DVFieldDCTBlocks per frame position (frame number mod cycle
    length) over runs of frames sampled across the clip, per cycle length."""
    samples = []
    for n in _sampled_frame_numbers(clip.num_frames):
        with clip.get_frame(n) as frame:
            field_blocks = frame.props.get('DVFieldDCTBlocks')
        if field_blocks is not None:
            samples.append((n, field_blocks))
    if not samples:
        raise Error(
            'Pulldown detection requires DVFieldDCTBlocks frame properties '
            'from annotate_dv_metadata. Alternatively, supply '
            'pulldown_pattern.'
        )

    means = {}
    for cycle_length in set(cycle_lengths):
        totals = [0] * cycle_length
        counts = [0] * cycle_length
        for n, field_blocks in samples:
            totals[n % cycle_length] += field_blocks
            counts[n % cycle_length] += 1
        means[cycle_length] = [
            total / count if count else None
            for total, count in zip(totals, counts)
        ]
    return means


def _census_matches(
    position_means: Sequence[Optional[float]],
    split_slots: FrozenSet[int],
    cycle_position: int
) -> bool:
    cycle_length = len(position_means)
    known_means = [mean for mean in position_means if mean is not None]
    if len(known_means) != cycle_length:
        return False
    split_positions = {
        (slot - cycle_position) % cycle_length for slot in split_slots
    }
    split_means = [known_means[p] for p in split_positions]
    clean_means = [
        known_means[p] for p in range(cycle_length)
        if p not in split_positions
    ]
    min_split = min(split_means, default=0)
    return (
        min_split >= DETECTION_MIN_SPLIT_FIELD_BLOCKS
        and max(clean_means, default=0)
        <= DETECTION_MAX_CLEAN_RATIO * min_split
    )


def detect_dv_pulldown(
    clip: VideoNode,
    *,
    cycle_position: Optional[int] = None,
    candidates: Sequence[Union[str, PulldownPattern]] = DETECTION_CANDIDATES,
) -> Tuple[Union[str, PulldownPattern], int]:
    """Determines which pulldown pattern a DV camcorder recorded with, and
    the clip's position in its cycle, from the DCT mode census frame
    properties (see :py:func:`annotate_dv_metadata`).

    Returns the pattern and the cycle position of the clip's first frame.
    """
    return _detect_pulldown(
        clip, cycle_position=cycle_position, candidates=candidates
    )


def _detect_pulldown(
    clip: VideoNode,
    *,
    cycle_position: Optional[int] = None,
    candidates: Sequence[Union[str, PulldownPattern]] = DETECTION_CANDIDATES,
    means: Optional[Dict[int, List[Optional[float]]]] = None,
    camera_phase: Optional[int] = None,
    camera_phase_known: bool = False,
    warn_overruled: bool = True,
) -> Tuple[Union[str, PulldownPattern], int]:
    """detect_dv_pulldown, optionally reusing field DCT means (which must
    cover the candidates' cycle lengths) and the camcorder slot phase
    already gathered, and optionally without warning when the video
    overrules the metadata."""
    # Candidates that are the same pattern written differently (e.g. "2:3"
    # and "2:3:2:3") are only considered once.
    if isinstance(candidates, (str, PulldownPattern)):
        candidates = (candidates,)
    unique_candidates: Dict[Tuple[int, ...], Union[str, PulldownPattern]] = {}
    for candidate in candidates:
        unique_candidates.setdefault(_canonical_pattern(candidate), candidate)
    if not unique_candidates:
        raise Error('No candidate pulldown patterns were supplied.')
    split_frames = {
        candidate: pulldown_split_frames(candidate)
        for candidate in unique_candidates.values()
    }
    if means is None:
        means = _field_dct_means(
            clip,
            [cycle_length for cycle_length, _ in split_frames.values()]
        )

    def matches_at(phase_for: Dict) -> List[Tuple]:
        return [
            (candidate, phase)
            for candidate, (cycle_length, split_slots) in split_frames.items()
            for phase in phase_for[candidate]
            if _census_matches(means[cycle_length], split_slots, phase)
        ]

    all_phases = {
        candidate: range(cycle_length)
        for candidate, (cycle_length, _) in split_frames.items()
    }
    if cycle_position is not None:
        found = matches_at({
            candidate: (cycle_position % cycle_length,)
            for candidate, (cycle_length, _) in split_frames.items()
        })
    else:
        if not camera_phase_known:
            camera_phase = _camera_slot_phase(clip)
        metadata_phases = {}
        for candidate in split_frames:
            phase = _metadata_position(candidate, camera_phase)
            metadata_phases[candidate] = () if phase is None else (phase,)
        found = matches_at(metadata_phases)
        if not found:
            found = matches_at(all_phases)
            if (
                found
                and warn_overruled
                and any(metadata_phases.values())
            ):
                warn(
                    'DV metadata disagrees with the pulldown cadence seen in '
                    'the compressed video across the clip. The time code may '
                    'not be locked to the cadence, or the cadence may break '
                    'within the clip. Using the cadence that best fits the '
                    'compressed video.'
                )

    if len(found) == 1:
        return found[0]

    position_means = {
        cycle_length: [
            None if mean is None else round(mean, 1)
            for mean in cycle_means
        ]
        for cycle_length, cycle_means in means.items()
    }
    if found:
        raise Error(
            f'Ambiguous pulldown detection {found}. Mean field DCT blocks by '
            f'frame position: {position_means}. Supply pulldown_pattern.'
        )
    all_means = [
        mean for cycle_means in means.values() for mean in cycle_means
        if mean is not None
    ]
    if max(all_means) < DETECTION_MIN_SPLIT_FIELD_BLOCKS:
        reason = (
            'Few or no frames were coded with field DCT, suggesting '
            'progressive video, too little motion in the sampled frames, or '
            'an encoder that doesn\'t use field DCT.'
        )
    elif min(all_means) > DETECTION_MAX_CLEAN_RATIO * max(all_means):
        reason = (
            'Field DCT occurs throughout the cycle, suggesting natively '
            'interlaced video.'
        )
    elif cycle_position is not None:
        reason = (
            f'Field DCT usage doesn\'t fit a candidate pattern at the '
            f'supplied cycle_position of {cycle_position}.'
        )
    else:
        reason = 'Field DCT usage doesn\'t fit a candidate pattern.'
    raise Error(
        f'Could not detect a pulldown pattern from the DV compressed video. '
        f'{reason} Mean field DCT blocks by frame position: '
        f'{position_means}. Supply pulldown_pattern.'
    )


def _census_fit_failed(
    position_means: Sequence[Optional[float]],
    num_frames: int
) -> bool:
    """Whether field DCT clearly fails to fit a pattern rather than being
    unable to tell: the clip spans at least two cycles, so one odd frame
    can't decide a position on its own, and with field DCT somewhere
    in the cycle well above the detection minimum, so low motion that
    only just reaches it doesn't count. Whether a failure is a cadence
    break, noise or natively interlaced video can't be told reliably from
    the means."""
    if (
        num_frames < 2 * len(position_means)
        or any(mean is None for mean in position_means)
    ):
        return False
    return max(
        mean for mean in position_means if mean is not None
    ) >= FIT_WARNING_MIN_FIELD_BLOCKS


def _supplied_pattern_position(
    clip: VideoNode,
    pulldown_pattern: Union[str, PulldownPattern]
) -> Optional[int]:
    """Cycle position for a supplied pattern: from DV metadata, but checked
    against where field DCT occurs when the clip has DVFieldDCTBlocks, so a
    time code that isn't locked to the cadence isn't trusted blindly. Warns
    if field DCT clearly fits a different pattern or clearly fits the
    pattern at no single position."""
    camera_phase = _camera_slot_phase(clip)
    metadata_position = _metadata_position(pulldown_pattern, camera_phase)
    has_census = False
    for n in range(min(CYCLE_INFERENCE_FRAMES, clip.num_frames)):
        with clip.get_frame(n) as frame:
            if 'DVFieldDCTBlocks' in frame.props:
                has_census = True
                break
    if not has_census:
        return metadata_position

    cycle_length, _ = pulldown_split_frames(pulldown_pattern)
    try:
        means = _field_dct_means(clip, [cycle_length] + [
            pulldown_split_frames(candidate)[0]
            for candidate in DETECTION_CANDIDATES
        ])
    except Error:
        return metadata_position  # No census in the sampled frames.

    def detect(candidates, warn_overruled=True):
        return _detect_pulldown(
            clip, candidates=candidates, means=means,
            camera_phase=camera_phase, camera_phase_known=True,
            warn_overruled=warn_overruled,
        )
    try:
        # Warns if the video overrules the metadata.
        return detect((pulldown_pattern,))[1]
    except Error:
        pass  # Doesn't fit, or too little motion to tell.
    try:
        other_pattern: Optional[Union[str, PulldownPattern]] = (
            detect(DETECTION_CANDIDATES, warn_overruled=False)[0]
        )
    except Error:
        other_pattern = None
    if (
        other_pattern is not None
        and _canonical_pattern(other_pattern)
        != _canonical_pattern(pulldown_pattern)
    ):
        warn(
            f'The compressed video fits the {_pattern_name(other_pattern)}'
            f' pulldown pattern rather than the supplied '
            f'{_pattern_name(pulldown_pattern)}. A cadence break within '
            f'the clip can also make one pattern look like another.'
        )
    elif other_pattern is None and _census_fit_failed(
        means[cycle_length], clip.num_frames
    ):
        fallback = (
            ' Using the position from DV metadata. Frames after a break '
            'may be woven wrongly, and are only flagged when their source '
            'frames carry user-bit slots.'
            if metadata_position is not None else ''
        )
        warn(
            f'Field DCT in the compressed video doesn\'t fit the '
            f'{_pattern_name(pulldown_pattern)} pulldown pattern at any '
            f'single position. The cadence may break within the clip, or '
            f'the video may be noisy or natively interlaced.{fallback}'
        )
    return metadata_position


def invert_dv_telecine(
    clip: VideoNode,
    *,
    pulldown_pattern: Union[str, PulldownPattern, None] = None,
    cycle_position: Optional[int] = None,
    tff: Optional[bool] = None,
) -> VideoNode:
    """Restores the original progressive frames from interlaced DV recorded
    by a camcorder in a pulled-down progressive mode, such as 24p (2:3:2:3)
    or 24p Advanced (2:3:3:2) over 60i.

    Rather than field matching, this relies on the cadence being known. DV
    camcorders lock the cadence to time code and may also record each frame's
    position in the cycle in their user bits. These are available as
    frame properties via :py:func:`vsfieldkit.annotate_dv_metadata`.

    If the pattern isn't supplied, it's detected from where the camcorder
    used field DCT coding (see :py:func:`detect_dv_pulldown`).
    """
    if clip.height % 2:
        raise Error('Interlaced clip must have an even height.')
    if tff is None:
        with clip.get_frame(0) as first_frame:
            field_based = first_frame.props.get('_FieldBased')
        # DV is bottom field first unless marked otherwise.
        tff = (field_based == FieldBased.FIELD_TOP)
    if pulldown_pattern is None:
        pulldown_pattern, cycle_position = detect_dv_pulldown(
            clip,
            cycle_position=cycle_position
        )
    interlaced_cycle_length, routes = pulldown_field_routes(
        pulldown_pattern,
        tff=tff
    )

    if all(top == bottom for top, bottom in routes) and sorted(
        top for top, _ in routes
    ) == list(range(interlaced_cycle_length)):
        # Every interlaced frame holds exactly one original frame (e.g. "2"
        # or "2:2"), so any position gives the same result.
        cycle_position = 0
    if cycle_position is None:
        cycle_position = _supplied_pattern_position(clip, pulldown_pattern)
    if cycle_position is None:
        if _slot_rotation(pulldown_pattern) is not None:
            reason = (
                'from DV metadata frame properties (DVPulldownSlot or '
                'DVTimecodeFrames, see annotate_dv_metadata)'
            )
        else:
            reason = (
                'as DV metadata only signals positions in 24p camcorder '
                'cadences (2:3:2:3 and 2:3:3:2, in any rotation)'
            )
        raise Error(
            f'Could not determine the clip\'s position in the pulldown cycle '
            f'{reason}. Supply cycle_position instead.'
        )
    cycle_position %= interlaced_cycle_length
    pattern_name = _pattern_name(pulldown_pattern)
    # Mismatches are judged only from the camcorder's user-bit slots, which
    # are written with the cadence. Time code may not be locked to the
    # cadence, so it's only used to find the starting position.
    rotation = _slot_rotation(pulldown_pattern)

    # Pad to whole cycles, starting at cycle position 0.
    lead_padding = cycle_position
    trail_padding = (
        -(lead_padding + clip.num_frames) % interlaced_cycle_length
    )
    padded = clip
    if lead_padding:
        padded = clip[0] * lead_padding + padded
    if trail_padding:
        padded = padded + clip[-1] * trail_padding
    progressive_cycle_length = len(routes)
    num_cycles = padded.num_frames // interlaced_cycle_length

    top_offsets = [top for top, _ in routes]
    bottom_offsets = [bottom for _, bottom in routes]
    if interlaced_cycle_length == 1:
        # Every frame holds one original frame. SelectEvery needs a cycle
        # of at least 2.
        top_sources = bottom_sources = padded
    else:
        top_sources = padded.std.SelectEvery(
            cycle=interlaced_cycle_length,
            offsets=top_offsets
        )
        bottom_sources = padded.std.SelectEvery(
            cycle=interlaced_cycle_length,
            offsets=bottom_offsets
        )
    # SeparateFields honors _FieldBased over its tff argument, so the
    # sources are marked TFF to make the top field come first.
    top_fields = top_sources.std.SetFieldBased(
        FieldBased.FIELD_TOP
    ).std.SeparateFields()[::2]
    bottom_fields = bottom_sources.std.SetFieldBased(
        FieldBased.FIELD_TOP
    ).std.SeparateFields()[1::2]
    woven = core.std.Interleave(
        (top_fields, bottom_fields)
    ).std.DoubleWeave(tff=True)[::2]

    # Trim output frames that would use any padding.
    def source_frames(n: int) -> Tuple[int, int]:
        cycle_start = (n // progressive_cycle_length) * interlaced_cycle_length
        top, bottom = routes[n % progressive_cycle_length]
        return cycle_start + top, cycle_start + bottom

    def is_real(n: int) -> bool:
        return all(
            lead_padding <= source < lead_padding + clip.num_frames
            for source in source_frames(n)
        )

    num_output_frames = num_cycles * progressive_cycle_length
    first_real = next(
        (n for n in range(num_output_frames) if is_real(n)),
        None
    )
    if first_real is None:
        raise Error(
            'Clip is too short to contain any complete progressive frames.'
        )
    last_real = next(
        n for n in reversed(range(num_output_frames)) if is_real(n)
    )
    # Padding only affects frames near the ends, so checking the first and
    # last two cycles of the kept range covers every frame that could use it.
    edge_frames = set(range(
        first_real,
        min(first_real + 2 * progressive_cycle_length, last_real + 1)
    )) | set(range(
        max(first_real, last_real + 1 - 2 * progressive_cycle_length),
        last_real + 1
    ))
    if not all(is_real(n) for n in edge_frames):
        raise Error(
            f'Pulldown pattern {pulldown_pattern!r} places original frames '
            f'out of order, which is not supported.'
        )

    def finalize_frame(
        n: int,
        f: Sequence[VideoFrame]
    ) -> VideoFrame:
        woven_frame, top_source_frame, bottom_source_frame = f
        padded_n = n + first_real
        top_source, bottom_source = source_frames(padded_n)
        earlier_frame = (
            top_source_frame if top_source <= bottom_source
            else bottom_source_frame
        )
        mismatched = None
        for source, source_frame in (
            (top_source, top_source_frame),
            (bottom_source, bottom_source_frame),
        ):
            if rotation is None:
                break
            reported = source_frame.props.get('DVPulldownSlot')
            if reported is not None:
                expected = (source + rotation) % CAMERA_CYCLE_LENGTH
                mismatched = mismatched or reported != expected

        props = dict(earlier_frame.props)
        props['_FieldBased'] = FieldBased.FIELD_PROGRESSIVE.value
        props.pop('_Field', None)
        props['DVPulldownPattern'] = pattern_name
        # A _Combed from the source describes the interlaced frame, not this
        # one. Frames made off-cadence may well be combed, so they're marked
        # for tools that act on _Combed.
        props.pop('_Combed', None)
        if mismatched is not None:
            props['DVPulldownMismatch'] = int(mismatched)
            props['_Combed'] = int(mismatched)
        progressive_frame = woven_frame.copy()
        progressive_frame.props = props
        return progressive_frame

    output = woven[first_real:last_real + 1]
    output = output.std.ModifyFrame(
        clips=(
            output,
            top_sources[first_real:last_real + 1],
            bottom_sources[first_real:last_real + 1],
        ),
        selector=finalize_frame
    )
    if clip.fps_num:
        fps = Fraction(clip.fps_num, clip.fps_den) * Fraction(
            progressive_cycle_length,
            interlaced_cycle_length
        )
        output = output.std.AssumeFPS(
            fpsnum=fps.numerator,
            fpsden=fps.denominator
        )
    return output
