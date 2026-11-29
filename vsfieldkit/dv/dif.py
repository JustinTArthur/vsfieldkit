"""DV DIF (Digital Interface Format) structure parsing.

Locates DIF frames within raw DV streams and common DV containers, then
extracts the 5-byte packs from the Subcode, VAUX, and AAUX areas of every DIF
sequence in a frame.

References:

- IEC 61834-2 -- DIF block structure
- FFmpeg libavformat/dv.c
"""
import os
import struct
import threading
from collections import Counter
from operator import itemgetter
from typing import (Callable, Dict, List, NamedTuple, Optional, Sequence,
                    Tuple, Union)

DIF_BLOCK_SIZE = 80
DIF_SEQUENCE_SIZE = 150 * DIF_BLOCK_SIZE  # 12,000 bytes
FRAME_SIZE_525_60 = 10 * DIF_SEQUENCE_SIZE  # 120,000 bytes
FRAME_SIZE_625_50 = 12 * DIF_SEQUENCE_SIZE  # 144,000 bytes

PACK_NO_INFO = 0xFF

# DIF block section types (SCT, the top 3 bits of a block's first ID byte).
SCT_HEADER = 0b000
SCT_SUBCODE = 0b001
SCT_VAUX = 0b010

# Frames checked for a DIF header block when validating a container's video.
DV_CHECK_FRAMES = 5

_MOV_ATOM_TYPES = (b'ftyp', b'moov', b'mdat', b'wide', b'free', b'skip')
_MOV_DV_FOURCCS = (
    b'dvc ', b'dvcp', b'dvpp', b'dv25', b'dv5n', b'dv5p', b'dvsd', b'dv50'
)

PathType = Union[str, 'os.PathLike[str]']


class FramePacks(NamedTuple):
    """The most common payload (PC1-PC4) for each pack header (PC0) found in
    a DV frame, by area.

    DV pack metadata is frame-level: VAUX and subcode packs are recorded
    repeatedly across the frame's DIF sequences. The most common payload per
    pack type is kept so that a payload damaged by a tape dropout doesn't
    override the intact copies.
    """
    subcode: Dict[int, bytes]
    vaux: Dict[int, bytes]
    aaux: Dict[int, bytes]
    vaux_sequence: Tuple[Tuple[int, bytes], ...]
    """VAUX packs in recorded order from the first DIF sequence carrying
    them, for multi-pack structures like TEXT HEADER + TEXT runs."""


def _most_common(counters: Dict[int, Counter]) -> Dict[int, bytes]:
    return {
        header: counter.most_common(1)[0][0]
        for header, counter in counters.items()
    }


def parse_frame(frame: Union[bytes, memoryview]) -> FramePacks:
    """Extract the packs from one DIF frame."""
    frame = memoryview(frame)
    subcode_packs: Dict[int, 'Counter[bytes]'] = {}
    vaux_packs: Dict[int, 'Counter[bytes]'] = {}
    aaux_packs: Dict[int, 'Counter[bytes]'] = {}
    vaux_sequence: Optional[Tuple[Tuple[int, bytes], ...]] = None

    for seq_start in range(0, len(frame) - DIF_SEQUENCE_SIZE + 1,
                           DIF_SEQUENCE_SIZE):
        seq = frame[seq_start:seq_start + DIF_SEQUENCE_SIZE]

        # Subcode: DIF blocks 1-2. Each carries 6 sync blocks of 8 bytes
        # (3-byte ID + 5-byte pack) following the 3-byte DIF block ID.
        for block_idx in (1, 2):
            block_start = block_idx * DIF_BLOCK_SIZE + 3
            for sync_block in range(6):
                offset = block_start + sync_block * 8 + 3
                header = seq[offset]
                if header != PACK_NO_INFO:
                    subcode_packs.setdefault(header, Counter())[
                        bytes(seq[offset + 1:offset + 5])
                    ] += 1

        # VAUX: DIF blocks 3-5, each with 15 packs following the DIF ID.
        this_seq_vaux = []
        for block_idx in (3, 4, 5):
            block_start = block_idx * DIF_BLOCK_SIZE + 3
            for pack_idx in range(15):
                offset = block_start + pack_idx * 5
                header = seq[offset]
                if header != PACK_NO_INFO:
                    payload = bytes(seq[offset + 1:offset + 5])
                    vaux_packs.setdefault(header, Counter())[payload] += 1
                    this_seq_vaux.append((header, payload))
        if vaux_sequence is None and this_seq_vaux:
            vaux_sequence = tuple(this_seq_vaux)

        # AAUX: one pack at the start of each of the 9 audio DIF blocks,
        # interleaved with video at block 6 + 16j.
        for j in range(9):
            offset = (6 + j * 16) * DIF_BLOCK_SIZE + 3
            header = seq[offset]
            if header != PACK_NO_INFO:
                aaux_packs.setdefault(header, Counter())[
                    bytes(seq[offset + 1:offset + 5])
                ] += 1

    return FramePacks(
        subcode=_most_common(subcode_packs),
        vaux=_most_common(vaux_packs),
        aaux=_most_common(aaux_packs),
        vaux_sequence=vaux_sequence or (),
    )


# Within a DIF sequence, blocks 6-149 are video except every 16th, which is
# audio. Each video block's 77-byte payload starts with STA|QNO, followed by
# the 4 luma DCT blocks (14 bytes each) and 2 chroma DCT blocks (10 bytes
# each). Each DCT block starts with a 9-bit DC coefficient followed by the
# DCT mode bit: 0 = 8-8 (frame) DCT, 1 = 2-4-8 (field) DCT.
_DCT_BLOCK_STARTS = (1, 15, 29, 43, 57, 67)
_VIDEO_BLOCKS = tuple(
    block for block in range(6, 150) if (block - 6) % 16
)
# Translation tables for counting set bits/nibbles in bulk:
_DCT_MODE_TABLE = bytes((byte >> 6) & 1 for byte in range(256))
_STA_TABLE = bytes(int(byte >> 4 != 0) for byte in range(256))
_census_getters: Dict[int, Tuple[Callable, Callable]] = {}


def _census_getters_for(frame_size: int):
    getters = _census_getters.get(frame_size)
    if getters is None:
        sta_offsets: List[int] = []
        mode_offsets: List[int] = []
        for seq_start in range(0, frame_size - DIF_SEQUENCE_SIZE + 1,
                               DIF_SEQUENCE_SIZE):
            for block in _VIDEO_BLOCKS:
                payload = seq_start + block * DIF_BLOCK_SIZE + 3
                sta_offsets.append(payload)
                mode_offsets.extend(
                    payload + start + 1 for start in _DCT_BLOCK_STARTS
                )
        getters = (
            itemgetter(*sta_offsets),
            itemgetter(*mode_offsets),
        )
        _census_getters[frame_size] = getters
    return getters


def dct_mode_census(frame: bytes) -> Tuple[int, int]:
    """Counts the frame's DCT blocks coded in 8-8 (frame) mode and in 2-4-8
    (field) mode, excluding macroblocks flagged with errors.

    DV encoders choose field DCT where the two fields of a block differ, so
    progressive frames (including pulled-down frames whose fields come from
    the same original frame) have few or no field DCT blocks, while frames
    mixing fields from different moments do wherever there's motion.
    """
    # Only whole DIF sequences, in case the frame was truncated.
    whole_size = len(frame) - len(frame) % DIF_SEQUENCE_SIZE
    if not whole_size:
        return 0, 0
    if whole_size != len(frame):
        frame = frame[:whole_size]
    get_stas, get_modes = _census_getters_for(whole_size)
    stas = bytes(get_stas(frame))
    modes = bytes(get_modes(frame))
    blocks_per_mb = len(_DCT_BLOCK_STARTS)
    if stas.translate(_STA_TABLE).count(1):
        valid_modes = bytearray()
        for mb_idx, sta in enumerate(stas):
            if not sta >> 4:
                valid_modes += modes[
                    mb_idx * blocks_per_mb:(mb_idx + 1) * blocks_per_mb
                ]
        modes = bytes(valid_modes)
    field_blocks = modes.translate(_DCT_MODE_TABLE).count(1)
    return len(modes) - field_blocks, field_blocks


def _avi_frame_locations(
    fp,
    file_size: int
) -> List[Tuple[List[Tuple[int, int]], int]]:
    """Frame locations of each candidate DV stream in a type 1 (iavs) or
    type 2 (vids) DV-AVI, including OpenDML (AVIX) extensions, by walking
    the RIFF tree.

    Candidates are the iavs and vids streams, in stream header order, and
    their chunks are matched by stream number with a video chunk suffix
    (``dc``, ``db``, or ``__``, which type 1 files may use). Without stream
    headers, all video chunks form one candidate. A RIFF or LIST size of 0,
    as an interrupted capture leaves, is taken to run to the end of the
    file. Each candidate comes with the number of its chunks skipped as
    empty, too small to hold a frame, or cut off by the end of the file.
    """
    stream_types: List[bytes] = []
    streams: Dict[bytes, Tuple[List[Tuple[int, int]], List[int]]] = {}

    def video_streams() -> List[bytes]:
        return [
            b'%02d' % idx for idx, stream_type in enumerate(stream_types)
            if stream_type in (b'iavs', b'vids')
        ]

    def stream_key(fourcc: bytes) -> Optional[bytes]:
        if fourcc[2:4] not in (b'dc', b'db', b'__'):
            return None
        streams_ = video_streams()
        if not streams_:
            return b''
        return fourcc[:2] if fourcc[:2] in streams_ else None

    def walk(offset: int, end: int):
        while offset + 8 <= end:
            fp.seek(offset)
            chunk_header = fp.read(8)
            if len(chunk_header) < 8:
                return
            fourcc = chunk_header[:4]
            (size,) = struct.unpack('<I', chunk_header[4:])
            body = offset + 8
            if fourcc in (b'RIFF', b'LIST'):
                if size == 0:
                    walk(body + 4, file_size)
                    return
                walk(body + 4, min(body + size, end))
            elif fourcc == b'strh':
                fp.seek(body)
                stream_types.append(fp.read(4))
            else:
                key = stream_key(fourcc)
                if (
                    key is None
                    and fourcc[:2] in video_streams()
                    and fourcc[2:4] not in (b'pc', b'tx')
                    and size >= FRAME_SIZE_525_60
                ):
                    # A frame-sized chunk of a video stream with an unknown
                    # type is noted, as a source plugin may decode it.
                    streams.setdefault(fourcc[:2], ([], [0]))[1][0] += 1
                elif key is not None:
                    locations, skipped = streams.setdefault(key, ([], [0]))
                    if (
                        size >= FRAME_SIZE_525_60
                        and body + size <= file_size
                    ):
                        locations.append((body, size))
                    else:
                        skipped[0] += 1
            offset = body + size + (size & 1)

    walk(0, file_size)
    return [
        (locations, skipped[0])
        for _, (locations, skipped) in sorted(streams.items())
    ]


def _mov_frame_locations(fp, file_size: int) -> List[Tuple[int, int]]:
    """Locations of DV frames in the first DV video track of a QuickTime or
    ISO-BMFF file, from the track's sample tables."""

    def atoms(offset: int, end: int):
        while offset + 8 <= end:
            fp.seek(offset)
            atom_header = fp.read(8)
            if len(atom_header) < 8:
                return
            (size,) = struct.unpack('>I', atom_header[:4])
            atom_type = atom_header[4:]
            body = offset + 8
            if size == 1:
                (size,) = struct.unpack('>Q', fp.read(8))
                body = offset + 16
            elif size == 0:
                size = end - offset
            if size < 8:
                return
            yield atom_type, body, offset + size
            offset += size

    def find(offset: int, end: int, *path: bytes):
        if not path:
            yield offset, end
            return
        for atom_type, body, atom_end in atoms(offset, end):
            if atom_type == path[0]:
                yield from find(body, atom_end, *path[1:])

    def read_table(offset: int, entry_format: str, count: int):
        fp.seek(offset)
        entry_size = struct.calcsize('>' + entry_format)
        data = fp.read(entry_size * count)
        return list(struct.iter_unpack('>' + entry_format, data))

    for trak_start, trak_end in find(0, file_size, b'moov', b'trak'):
        sample_table = {}
        for stbl_start, stbl_end in find(
            trak_start, trak_end, b'mdia', b'minf', b'stbl'
        ):
            for atom_type, body, atom_end in atoms(stbl_start, stbl_end):
                sample_table[atom_type] = body
        if not {b'stsd', b'stsz', b'stsc'} <= sample_table.keys():
            continue
        fp.seek(sample_table[b'stsd'] + 8)  # version/flags + entry count
        sample_description = fp.read(8)
        if sample_description[4:8] not in _MOV_DV_FOURCCS:
            continue

        fp.seek(sample_table[b'stsz'] + 4)
        uniform_size, sample_count = struct.unpack('>II', fp.read(8))
        if uniform_size:
            sizes = [uniform_size] * sample_count
        else:
            sizes = [
                size for (size,) in read_table(
                    sample_table[b'stsz'] + 12, 'I', sample_count
                )
            ]

        fp.seek(sample_table[b'stsc'] + 4)
        (stsc_count,) = struct.unpack('>I', fp.read(4))
        samples_per_chunk_runs = read_table(
            sample_table[b'stsc'] + 8, 'III', stsc_count
        )

        if b'co64' in sample_table:
            offsets_atom, offset_format = sample_table[b'co64'], 'Q'
        elif b'stco' in sample_table:
            offsets_atom, offset_format = sample_table[b'stco'], 'I'
        else:
            continue
        fp.seek(offsets_atom + 4)
        (chunk_count,) = struct.unpack('>I', fp.read(4))
        chunk_offsets = [
            offset for (offset,) in read_table(
                offsets_atom + 8, offset_format, chunk_count
            )
        ]

        locations = []
        sample_idx = 0
        run_idx = 0
        for chunk_idx, chunk_offset in enumerate(chunk_offsets):
            chunk_number = chunk_idx + 1
            while (
                run_idx + 1 < len(samples_per_chunk_runs)
                and samples_per_chunk_runs[run_idx + 1][0] <= chunk_number
            ):
                run_idx += 1
            samples_in_chunk = samples_per_chunk_runs[run_idx][1]
            position = chunk_offset
            for _ in range(samples_in_chunk):
                if sample_idx >= len(sizes):
                    break
                locations.append((position, sizes[sample_idx]))
                position += sizes[sample_idx]
                sample_idx += 1
        return locations
    return []


FRAME_START_SIZE = 4 * DIF_BLOCK_SIZE


def _is_frame_start(data: bytes, channel: int) -> bool:
    """Whether data starts like a DV frame (DIF sequence 0) of the given
    channel: a header block, then two subcode blocks and a VAUX block, as
    every DIF sequence begins (IEC 61834-2). Checking the structure rather
    than only the header block's ID keeps zeros or other data from passing.

    The channel is the FSC flag of SMPTE ST 314 Table 1, which distinguishes
    the two channels of its 50 Mb/s structure (Figure 2). IEC 61834-2
    (Figure 66) fixes that bit at 0, as does ST 314 for 25 Mb/s.
    """
    if len(data) < FRAME_START_SIZE:
        return False
    header = data[:3]
    if not (
        header[0] >> 5 == SCT_HEADER
        and header[1] >> 4 == 0  # Dseq: sequence 0
        and (header[1] >> 3) & 1 == channel  # FSC
        and header[2] == 0  # DBN
    ):
        return False
    for block, section in ((1, SCT_SUBCODE), (2, SCT_SUBCODE), (3, SCT_VAUX)):
        block_id = data[block * DIF_BLOCK_SIZE:block * DIF_BLOCK_SIZE + 2]
        if (
            block_id[0] >> 5 != section
            or block_id[1] >> 4 != 0
            or (block_id[1] >> 3) & 1 != channel
        ):
            return False
    return True


class DVFile:
    """Random access to the DIF frames of a raw DV stream, DV-AVI, or
    QuickTime DV file. Safe for concurrent reads from multiple threads."""

    def __init__(self, path: PathType):
        self.path = os.fspath(path)
        self._file = open(self.path, 'rb')
        self._lock = threading.Lock()
        file_size = os.fstat(self._file.fileno()).st_size

        magic = self._file.read(12)
        self._locations: Optional[Sequence[Tuple[int, int]]] = None
        self.skipped_chunks = 0
        # Earlier video streams of a container that didn't hold DV.
        self.video_streams_skipped = 0
        candidates: Optional[List[Tuple[List[Tuple[int, int]], int]]] = None
        if magic[:4] == b'RIFF' and magic[8:12] in (b'AVI ', b'AVIX'):
            self.container = 'avi'
            candidates = _avi_frame_locations(self._file, file_size)
        elif magic[4:8] in _MOV_ATOM_TYPES:
            self.container = 'mov'
            candidates = [(_mov_frame_locations(self._file, file_size), 0)]
        else:
            self.container = 'dv'

        if candidates is not None:
            if not any(locations for locations, _ in candidates):
                self._file.close()
                raise ValueError(
                    f'No DV video frames found in {self.path!r}.'
                )
            # The first stream whose opening frames hold DV. A few frames
            # are checked, so one damaged header doesn't reject the file.
            for locations, skipped_chunks in candidates:
                first_frame = next((
                    start for start in (
                        self._read(offset, FRAME_START_SIZE)
                        for offset, _ in locations[:DV_CHECK_FRAMES]
                    )
                    if _is_frame_start(start, channel=0)
                ), b'')
                if first_frame:
                    self._locations = locations
                    self.skipped_chunks = skipped_chunks
                    break
                if locations:
                    self.video_streams_skipped += 1
            else:
                self._file.close()
                raise ValueError(
                    f'The video in {self.path!r} does not appear to be DV.'
                )
        else:
            first_frame, self._raw_frame_size = self._raw_dv_layout(
                file_size
            )

        # DSF flag in the header DIF block distinguishes the 625-line system
        # from the 525-line system.
        self.is_625_50 = bool(first_frame[3] & 0x80)

        if self._locations is None:
            self.num_frames = file_size // self._raw_frame_size
        else:
            self.num_frames = len(self._locations)

    def _raw_dv_layout(self, file_size: int) -> Tuple[bytes, int]:
        """Validates that a raw stream holds DV frames and determines their
        size, including two-channel 50 Mb/s (DVCPRO 50, SMPTE ST 314)
        frames. Returns the start of the first valid frame and the frame
        size.

        The stream is read as consecutive channel-sized units for each line
        system. The system whose units most often start a first-channel
        frame with a matching system flag (DSF) is used. A unit starting a
        second-channel frame, with the channel flag in its header, subcode
        and VAUX blocks, only occurs in 50 Mb/s streams, so a single one
        means two channels, whatever its DSF. Damage to some leading units
        doesn't reject the file, but enough damage to every second-channel
        unit checked would make a 50 Mb/s stream read as 25 Mb/s.
        """
        if file_size < FRAME_START_SIZE:
            self._file.close()
            raise ValueError(f'{self.path!r} is too small to be DV.')
        best: Optional[Tuple[int, bytes, int]] = None
        for channel_size in (FRAME_SIZE_525_60, FRAME_SIZE_625_50):
            is_625_50 = channel_size == FRAME_SIZE_625_50
            first_channel, second_channel = 0, 0
            first_start = b''
            for unit in range(2 * DV_CHECK_FRAMES):
                offset = unit * channel_size
                if offset + FRAME_START_SIZE > file_size:
                    break
                start = self._read(offset, FRAME_START_SIZE)
                if (
                    _is_frame_start(start, channel=0)
                    and bool(start[3] & 0x80) == is_625_50
                ):
                    first_channel += 1
                    first_start = first_start or start
                elif _is_frame_start(start, channel=1):
                    second_channel += 1
            if first_start and (best is None or first_channel > best[0]):
                channels = 2 if second_channel else 1
                best = (first_channel, first_start, channel_size * channels)
        if best is None:
            self._file.close()
            if file_size < FRAME_SIZE_525_60:
                raise ValueError(f'{self.path!r} is too small to be DV.')
            raise ValueError(f'{self.path!r} does not appear to be DV.')
        _, first_start, frame_size = best
        if file_size < frame_size:
            self._file.close()
            raise ValueError(f'{self.path!r} is too small to be DV.')
        return first_start, frame_size

    def _read(self, offset: int, size: int) -> bytes:
        if hasattr(os, 'pread'):
            return os.pread(self._file.fileno(), size, offset)
        with self._lock:
            self._file.seek(offset)
            return self._file.read(size)

    def read_frame(self, n: int) -> bytes:
        if self._locations is None:
            return self._read(
                n * self._raw_frame_size,
                self._raw_frame_size
            )
        offset, size = self._locations[n]
        return self._read(offset, size)

    def frame_packs(self, n: int) -> FramePacks:
        return parse_frame(self.read_frame(n))

    def close(self):
        self._file.close()
