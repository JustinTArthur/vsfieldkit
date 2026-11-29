Usage
=====

Installation
------------
vsfieldkit is `hosted on PyPI <https://pypi.org/project/vsfieldkit/>`_ so it's
as simple as using your favorite installer:

.. code-block:: bash

    python -m pip install vsfieldkit

.. code-block:: bash

    poetry add vsfieldkit

To add to a specific scripts directory:


.. code-block:: bash

    python -m pip install --target=./my_scripts_dir vsfieldkit


The package uses semantic versioning to indicate backwards
compatible changes to the API.

As the developer does not have Windows, vsrepo is not officially supported.
That said, it seems to be able to install vsfieldkit.

Dependencies
^^^^^^^^^^^^
For most functions, just VapourSynth. The
:py:func:`~vsfieldkit.fill_analog_frame_ends` function requires the FillBorders
and either the ContinuityFixer or EdgeFixer plugins. Generating a resampling
kernel with :py:func:`~vsfieldkit.kernels.prepare_nnedi3_chroma_upsampler`
requires the nnedi3 plugin.

Functions
---------
Reinterpreting
^^^^^^^^^^^^^^
.. autofunction:: vsfieldkit.assume_bff(clip) -> VideoNode

.. autofunction:: vsfieldkit.assume_progressive(clip) -> VideoNode

    For progressive content that has been interlaced and has vertical chroma
    subsampling, :py:func:`vsfieldkit.resample_as_progressive` or
    :py:func:`vsfieldkit.upsample_as_progressive` could be considered as well.

.. autofunction:: vsfieldkit.assume_tff(clip) -> VideoNode

Deinterlacing
^^^^^^^^^^^^^
.. function:: vsfieldkit.bob(clip, shift=True, tff=None, \
        keep_field_property=True, kernel=core.resize.Spline36, \
        dither_type='random')

    A simple bob deinterlacer. Returns a clip of progressive frames, each
    consisting of a field from the original interlaced clip in order of its
    original capture. As interlaced fields have half the resolution of a given
    moment, the new frames are stretched up to the original clip's height.

    If shifting for playback comfort, VapourSynth R58 and above provides a
    built-in :py:func:`resize.Bob` that should be used instead as it provides
    near-identical functionality. From R83, :py:func:`resize.Bob` marks its
    frames progressive without ``_Field``, as with ``keep_field_property``
    set to ``False`` here.

    :param VideoNode clip: Video with interlaced frames to bob into the
        resulting clip.

    :param bool shift: Whether to shift the lines during scaling to account for
        the field's position in a full frame. Recommended if the output is
        intended for playback.

    :param bool tff:
        Specifies the field order to assume when scanning progressive footage
        or clips without field order marking. ``True`` assumes top-field-first.
        ``False`` for bottom-field-first.

    :param Resizer kernel:
        Resampling/resizing function from vapoursynth.core.resize to use to
        stretch the fields to the target frame height. Defaults to
        :py:func:`resize.Spline36`.

    :param str dither_type:
        If video is processed at a higher bit depth internally before being
        returned to an original depth of less than 16 bits per plane, this
        dithering method will be used to avoid banding and other unnatural
        artifacts caused by rounding at low bit rate.

.. function:: vsfieldkit.resample_as_progressive( \
        clip, \
        subsampling_kernel=resample_chroma_with_spline36, \
        upsampling_kernel=resample_chroma_with_spline36, \
        dither_type='random' \
    ) -> VideoNode

    This can be used instead of :py:func:`vsfieldkit.assume_progressive`
    when progressive content has been encoded interlaced with vertical chroma
    subsampling.

    The primary use-case for this is removing 2:2 pulldown on 25p content
    that's been hard-telecined to 50i in DV, DVB, or DVD formats with 4:2:0
    chroma subsampling. It can also be used to resample chroma on frames
    created with field-matching that pulled up other pulldown patterns.

    When progressive content is encoded as interlaced pictures with 4:2:0
    chroma subsampling, the chroma samples span alternating instead of adjacent
    lines of a frame. Simply marking/assuming such clips as progressive could
    result in color samples being attributed to the wrong lines (bleeding), and
    in those cases this function can be used instead. It will prevent bleeding,
    though as this comes up with new samples for the progressive content, it
    results in loss of original color precision.

    If you wish to perform additional processing before the final chroma
    subsampling is restored, use :py:func:`vsfieldkit.upsample_as_progressive`
    instead.

    :param VideoNode clip: Video with progressive frames encoded as interlaced
        with vertical subsampling.

    :param Resizer subsampling_kernel:
        Resampling/resizing function to use to restore deinterlaced chroma to =
        the original chroma height. Defaults to
        :py:func:`vsfieldkit.kernels.resample_chroma_with_spline36`.

    :param Resizer upsampling_kernel:
        Resampling/resizing function to use for upsampling sub-sampled
        chroma. Must be interlacing-aware like most of VapourSynth's
        built in :external+vapoursynth:doc:`functions/video/resize` functions.
        Defaults to
        :py:func:`vsfieldkit.kernels.resample_chroma_with_spline36`.

        If the nnedi3 VapourSynth plugin is present,
        :py:func:`vsfieldkit.kernels.prepare_nnedi3_chroma_upsampler`
        can be used to create a suitable upsampling kernel employing
        the nnedi3 model.

    :param str dither_type:
        If video is processed at a higher bit depth internally before being
        returned to an original depth of less than 16 bits per plane, this
        dithering method will be used to avoid banding and other unnatural
        artifacts caused by rounding at low bit rate.

.. function:: vsfieldkit.scan_interlaced( \
        clip, \
        warmup_clip=None, \
        tff=None, \
        chroma_subsample_scanning=ChromaSubsampleScanning.SCAN_LATEST, \
        attack_factor=None, \
        decay_factor=None, \
        decay_base=None, \
        dither_type='random', \
        post_processing=(), \
        post_processing_blend_kernel=core.resize.Spline36, \
    ) -> VideoNode

    Returns a new clip where interlaced fields from the original clip are
    painted onto each frame in their correct position moment-by-moment like
    an interlaced scan display would. This is sometimes referred to as display
    interlacing, phosphor deinterlacing, or simply interlaced scan.
    Like bob deinterlacing, it doubles the amount of frames used to portray
    the moments represented in the interlaced footage.

    Interlaced content is typically stored or transmitted with two moments
    interlaced into one frame and each moment only appearing in that one frame.
    This balances the destructive compression of time and image resolution. The
    frames generated by ``scan_interlaced`` will repeat a field from the
    previous moment, losing that compression advantage. Additionally, they
    can't be treated as interlaced by downstream filters or playback systems
    that expect a field's picture to only appear once. Because of this, they
    are marked as progressive by the function. It might be better to call this
    function a "display interlacer" rather than a deinterlacer.

    This was inspired by `Juha Jeronen <https://github.com/Technologicat>`_'s
    wonderful Phosphor deinterlacer for VideoLAN's
    `VLC media player <https://www.videolan.org/vlc/>`_. This code was not
    derived from it, but it tries to at least keep the subsampling
    nomenclature the same.

    More background and some examples can be found in the
    :doc:`scan_interlaced_deep_dive`.

    :param VideoNode clip: Video with interlaced frames to scan to
        the resulting clip.

    :param VideoNode warmup_clip:
        The first field from the main clip will be painted alongside the last
        field of the warmup clip if supplied. This can allow seamless splicing
        of scan_interlace output with other clips. If no warmup clip is
        supplied, black scanlines are used to warm up that field.

    :param bool tff:
        Specifies the field order to assume when scanning progressive footage
        or clips without field order marking. ``True`` assumes top-field-first.
        ``False`` for bottom-field-first. Applies to the main clip and/or the
        warmup clip if either have not-explicitly-interlaced frames.

    :param ChromaSubsampleScanning chroma_subsample_scanning:
        When Chroma is sub-sampled vertically, such as in Y'CbCr 4:2:0 clips,
        a decision must be made on how to present the color of the newly-laced
        scan lines in the final frames because those frames will be marked as
        progressive. Progressive frames don't have chroma samples for
        alternating scan lines. Without a chroma scanning decision, the first
        line's color would bleed into the second line, which was scanned from a
        different moment, third into the fourth… resulting in thicker visual
        comb lines and lines having color untrue to their source material.

        Enumerations are available on the vsfieldkit top level module and the
        :py:class:`~vsfieldkit.ChromaSubsampleScanning` enum.

    :param Factor attack_factor:
        Amount by which to brighten lines that have been scanned in the
        current moment. Usually expressed as a
        :py:class:`float`, :py:class:`~decimal.Decimal` or
        :py:class:`~fractions.Fraction` where ``1`` means the newly
        scanned line is not brightened, ``2`` means the line is doubled
        in brightness.

    :param Factor decay_factor:
        Amount by which to dim the lines scanned in the previous moment,
        exposing the ``decay_base`` clip. This simulates the decay of cathode
        ray tube phosphors in the moments after they've been scanned onto and
        the persistence of vision in humans.

        Usually expressed as a :py:class:`float`, :py:class:`~decimal.Decimal`
        or :py:class:`~fractions.Fraction` where ``1`` means the
        previously-laced scan lines are completely replaced by lines from the
        decay_base clip, ``0.5`` means the clip is dimmed half and ``0`` means
        there is no dimming at all. ``decay_base`` can be used to dim
        to a background other than solid black.

    :param VideoNode decay_base:
        A background clip that previously-scanned scan lines should be dimmed
        to instead of black. Ignored if ``decay_factor`` is not set. Should be
        one frame long. The frame will be re-used.

    :param str dither_type:
        If video is processed at a higher bit depth internally before being
        returned to an original depth of less than 16 bits per plane, this
        dithering method will be used to avoid banding and other unnatural
        artifacts caused by rounding colors to the nearest integer.

    :param Sequence[InterlacedScanPostProcessor] post_processing:
        Post-processing steps to run on the frames resulting from interlaced
        scanning. At the moment, only
        :py:attr:`~vsfieldkit.InterlacedScanPostProcessor.BLEND_VERTICALLY` is
        available.

        Enumerations are available on the vsfieldkit top level module and the
        :py:class:`~vsfieldkit.InterlacedScanPostProcessor` enum.

.. function:: vsfieldkit.upsample_as_progressive(clip, \
        upsample_horizontally=False, \
        kernel=resample_chroma_with_spline36 \
    ) -> VideoNode

    Returns a clip now marked as progressive and with any vertical chroma
    subsampling removed so that previously-alternating chroma lines will be
    laid out in the correct one-line-after-another order for progressive
    content.

    This can be used instead of :py:func:`vsfieldkit.assume_progressive`
    when the progressive frames have been encoded interlaced and additional
    processing is desired before restoring the target chroma sub-sampling.

    .. code-block:: python
        :caption: Example

        # Interpret as progressive, removing vertical chroma subsampling
        upsampled = vsfieldkit.upsample_as_progressive(clip)

        # Additional processing:
        fixed_edges = awsmfunc.bbmod(upsampled, left=2, right=3)

        # Restore original subsampling with favorite kernel then output:
        resampled = fixed_edges.resize.Spline36(format=clip.format)
        resampled.set_output()

    :param bool upsample_horizontally:
        Whether or not to horizontally upsample. The function will always
        vertically upsample if applicable.

    :param Resizer kernel:
        Resampling/resizing function to use for upsampling sub-sampled
        chroma. Must be interlacing-aware like most of VapourSynth's
        built in :external+vapoursynth:doc:`functions/video/resize` functions.
        Defaults to
        :py:func:`vsfieldkit.kernels.resample_chroma_with_spline36`.

        If the nnedi3 VapourSynth plugin is present,
        :py:func:`vsfieldkit.kernels.prepare_nnedi3_chroma_upsampler`
        can be used to create a suitable upsampling kernel employing
        the nnedi3 model.

Interlacing
^^^^^^^^^^^
.. note::
    VapourSynth's vspipe does not inspect frame properties so assumes it's
    outputting progressive frames in the YUV4MPEG2 headers it supplies. If
    needing to output interlaced frames, either supply manual interlacing hints
    to whatever is receiving the vspipe output or use
    :py:func:`vsfieldkit.output_frame_inferred_y4m` to have the script itself
    produce output with interlace-aware metadata.

.. function:: vsfieldkit.interlace( \
        clip, \
        *, \
        tff, \
        prefilter=None, \
        subsampling_kernel=resample_chroma_with_spline36, \
        upsampling_kernel=resample_chroma_with_spline36, \
        dither_type='random' \
    ) -> VideoNode

    Interlaces a progressive clip whose frame rate is the desired field rate,
    such as 1080p50 to 1080i25 or 480p59.94 to 480i29.97. Each interlaced
    frame takes its first field from one progressive frame and its second
    field from the next, so 2N progressive frames become N interlaced frames
    at half the frame rate. A trailing odd frame is dropped.

    By default, alternate lines are simply discarded, which causes interlace
    twitter and aliasing on fine vertical detail. For most uses, such as
    producing interlaced video for broadcast or distribution, supply
    ``prefilter=InterlacingFilter.WHP315`` to apply an anti-alias filter
    first:

    .. code-block:: python

        interlaced = vsfieldkit.interlace(
            clip,
            tff=True,
            prefilter=vsfieldkit.InterlacingFilter.WHP315
        )

    Do any scaling or color conversion before interlacing. Filtering only
    uses VapourSynth's built-in ``std`` and ``resize`` plugins and works in
    32-bit float internally.

    :param VideoNode clip:
        Progressive video to be interlaced. Must have an even height. Any
        ``_FieldBased`` property on its frames is ignored.

    :param bool tff:
        Whether the top field is the first field from the frame to be
        displayed during interlaced-aware playback. If False, the bottom
        field is first.

    :param prefilter:
        A filter to apply to the progressive frames before their lines are
        split into fields: a built-in :py:class:`~vsfieldkit.InterlacingFilter`
        or a custom :py:class:`~vsfieldkit.VerticalTemporalKernel`. If
        ``None`` (the default), lines are discarded with no filtering.
    :type prefilter:
        typing.Union[InterlacingFilter, VerticalTemporalKernel, None]

    :param Resizer subsampling_kernel:
        Used to restore vertical chroma subsampling (per field) after
        interlacing, for formats like Y′CbCr 4:2:0.

    :param Resizer upsampling_kernel:
        Used to remove vertical chroma subsampling from the progressive
        frames before they are interlaced.

    .. note::
        Without a ``prefilter``, or with a zero-phase one such as
        ``InterlacingFilter.WHP315``, ``HHI`` or ``WESTON``, vertically
        subsampled chroma is filtered (if at all) at its own resolution and
        woven without any resampling, so neither kernel is used. This keeps
        the static vertical chroma detail that interlaced Y′CbCr 4:2:0 can
        carry across its two fields, which per-field resampling would lose.
        Each field's chroma keeps the original ``_ChromaLocation``, following
        VapourSynth's (zimg's) siting convention for interlaced 4:2:0. The
        kernels are only used with prefilters that aren't zero phase, like
        ``InterlacingFilter.CAMERA``, which would otherwise shift chroma
        twice as far as luma.

        Clips with vertical chroma subsampling need a height that is a
        multiple of 4 to be interlaced.

    :param str dither_type:
        Dithering used when converting back from the internal format to
        a lower bit depth.

.. function:: vsfieldkit.telecine( \
        clip, \
        *, \
        tff, \
        pulldown_pattern=None, \
        fpsnum=None, \
        fpsden=1, \
        interlace_progressive_chroma=True, \
        pre_subsample_fields=False, \
        prefilter=None, \
        subsampling_kernel=resample_chroma_with_spline36, \
        upsampling_kernel=resample_chroma_with_spline36, \
        dither_type='random' \
    ) -> VideoNode

    Interlaces the given progressive clip by spreading its content over
    interlaced fields according to a given interlaced frame rate or a given
    pull-down pattern.
    
    :param VideoNode clip:
        Progressive video to be interlaced. Must have an even height.
    
    :param bool tff:
        Whether the top field is the first field from the frame to be
        displayed during interlaced-aware playback. If False, the bottom
        field is first.
    
    :param typing.Union[str, PulldownPattern, None] pulldown_pattern:
        A string of numbers seperated by colons, where each number
        indicates for how many field durations to include each frame from
        the original clip in the new interlaced clip. A field duration is
        half the interlaced frame duration.
    
        For example, the popular "2:3" pattern will include the first
        original progressive frame for 2 field durations in the new
        interlaced clip. It will then include parts of the second original
        frame for 3 field durations. The pattern repeats, so the third
        original frame is included for 2 field durations of the new clip
        and so-on.

        Some common pulldown pattern enumerations are available on the
        top level module or the :py:class:`~vsfieldkit.PulldownPattern` enum.
        They can be supplied instead of a ``str``.
    
        Either ``pulldown_pattern`` or ``fpsnum`` must be supplied
    
    :param int fpsnum:
        The numerator of the speed of the new interlaced clip in
        frames-per-second. When supplied, the original progressive frames
        will be pulled down or up to stretch across interlaced fields so
        that parts of the original frame would be displayed at the same
        time they occurred in the original clip.
    
        A denominator can be supplied in the corresponding ``fpsden``
        argument.
    
        This allows flexibility of input and output frame rates and will
        consistently produce the lowest-judder interlaced representation
        of the original clip. For example, when going from 24000/1001
        progressive FPS to ``fpsnum=30_000`` and ``fpsden=1_001``, the
        footage will appropriately end up in the popular the 2:3 pulldown
        pattern (though may not start at the "2" in the cycle). Note that
        this virtual time-based telecine will drop original content if
        needed to meet the new time base.
    
    :param int fpsden:
        The denominator to use with a supplied ``fpsnum`` (numerator) for
        virtual time-based telecine. If not supplied, this defaults to
        ``1``.
    
    :param bool interlace_progressive_chroma:
        If ``False``, when both fields of an interlaced frame would come
        from the same original progressive frame, simply use that
        progressive frame and call it interlaced (fake interlacing). This
        results in material with vertical chroma subsampling remaining
        unbroken and unblurred if a downstream deinterlacer or display
        upsampler treats the clean frames as progressive.
    
        Defaults to ``True``.
    
    :param bool pre_subsample_fields:
        Crushes chroma to half its original resolution prior to upsampling
        for interlacing. This can be a way to produce output that is
        displayed consistently accross a variety of deinterlacers and
        display upsamplers that might otherwise be susceptible to artifacts
        from chroma upsampling error (CUE) or interlaced chroma problem
        (ICP).

    :param prefilter:
        A filter to apply before lines are split into fields, as with
        :py:func:`vsfieldkit.interlace`: a built-in
        :py:class:`~vsfieldkit.InterlacingFilter` or a custom
        :py:class:`~vsfieldkit.VerticalTemporalKernel`. The pulled-down
        frames are filtered as the field-rate sequence they'll be displayed
        as, which reduces interlace twitter on fine vertical detail when shown
        on interlaced displays or through simple deinterlacers.

        Vertical-temporal filters like ``InterlacingFilter.WHP315`` take a
        little vertical detail from neighboring frames, which can leave faint
        traces of moving edges across a change of film frame. A purely
        vertical filter, like ``InterlacingFilter.HHI`` or a custom
        single-frame kernel, avoids that.

        As with :py:func:`vsfieldkit.interlace`, zero-phase filters process
        vertically subsampled chroma at its own resolution without
        resampling.

        Because every field is filtered, inverse telecine can no longer
        recover the original frames losslessly, and this can't be combined
        with ``interlace_progressive_chroma=False``. It also can't be combined
        with ``pre_subsample_fields``, as filtering would make the fields'
        crushed chroma differ again. Defaults to ``None``.
    :type prefilter:
        typing.Union[InterlacingFilter, VerticalTemporalKernel, None]

    .. note::
        The word *telecine* is often ascribed to the process of scanning
        physical film media to digital video. This function does not interact
        with physical telecine systems or color suites. It is instead a
        virtual equivalent of what telecine machinery would accomplish when
        scanning physical film media to an interlaced video signal such as NTSC
        or PAL.

.. autofunction:: vsfieldkit.weave_fields(clip) -> VideoNode

Repair
^^^^^^
.. function:: vsfieldkit.fill_analog_frame_ends( \
        clip, \
        top_blank_width=None, \
        bottom_blank_width=None, \
        continuity_radius=(5,), \
        luma_splash_radius=1, \
        original_format=None, \
        restore_blank_detail=False, \
        prefill_mode='fillmargins' \
    ) -> VideoNode

    Fills the beginning and end half-lines from frames digitized from or
    for PAL/NTSC/SECAM signal. These lines are often half-blanked so that a CRT
    monitor's electron beam won't light up phosphors as it zig-zags from the
    bottom of screen to the top to start painting the next frame.

    It aims to interpolate only the missing data, leaving clean pixels
    in-tact. Interpolation is performed by repetition and averaging of adjacent
    line data using the FillBorders plugin followed by least-squares regression
    using the ContinuityFixer or EdgeFixer plugin.

    If the bottom black bar coincides with head-switching noise from a camera
    or VCR, the bottom bar repair will not be useful.

    :param VideoNode clip:
        Video from or for analog source. Can be in its original interlaced form
        or de-interlaced.

    :param int top_blank_width:
        Width in pixels of the top-left black bar at its longest, including any
        horizontal fade. If not supplied, assumed to be 65% of the top line.
        Set to ``0`` to not attempt top line repair.

    :param int bottom_blank_width:
        Width in pixels of the bottom-right black bar at its longest, including
        any horizontal fade. If not supplied, assumed to be 65% of the bottom
        line.  Set to ``0`` to not attempt bottom line repair.

    :param continuity_radius:
        Number of rows next to the black bar to use as input for interpolating
        the new pixels to generate inside the bar.
    :type continuity_radius: int or Sequence[int]

    :param int luma_splash_radius:
        Repair this many extra rows of luma data above or below the half line.
        Adjacent picture data is often damaged by the black bar if the video's
        fields are resized from their original signal height (e.g. from 486i
        to 480i for NTSC to fit a DVD or DV stream) or if the studio applied
        artificial sharpening.

        If the adjacent rows have correct brightness even if they're gray, this
        can be set to 0 to persist the clean luma data. The function's
        adjustments for chroma sub-sampling should address adjacent gray area.

    :param original_format:
        If the clip to repair has been up-sampled for editing (e.g. from
        YUV420P8 to YUV422P16), pass in the original clip's format here
        so that correct assumptions are made for damage repair decisions.
    :type original_format: PresetVideoFormat, VideoFormat, VideoNode or int

    :param bool restore_blank_detail:
        In rare cases where the black bars contain salvageable image data, this
        can be used to merge some of that original data on top of the
        filled-and-continued repair of the bar. Otherwise, this introduces
        noise.

    :param str prefill_mode:
        How to fill the blank line prior to interpolation. This is
        passed directly to the fillborders plugin. This pre-fill is
        used to improve the quality of the least-squares regression that is
        applied afterwards.

        As of fillborders v2, possible values are ``"fillmargins"``,
        ``"mirror"``, and ``"repeat"``.

DV
^^
Functions for Digital Video (DV and DVCAM) as defined by IEC 61834. The DV
codec subsamples chroma per field and records rich per-frame metadata
alongside the picture, both of which typical source plugins ignore.

When reading metadata, frames with the two-channel 50 Mb/s structure of
SMPTE ST 314 (DVCPRO 50) are also recognized, but DVCPRO formats are
otherwise untested.

.. function:: vsfieldkit.annotate_dv_metadata( \
        clip, \
        dv_path, \
        *, \
        strict=False, \
        colorimetry=True \
    ) -> VideoNode

    Returns the clip with frame properties describing the DV metadata recorded
    in the DIF stream of the corresponding frame of a DV file: time code, time
    code user bits, recording date and time, video source and source control
    flags, and camera settings.

    The clip is expected to be a frame-accurate decode of ``dv_path``, as
    produced by source plugins like BestSource or FFMS2. Metadata is read
    lazily as frames are requested. Only the locations of frames are found
    up front, which for DV-AVI means reading every chunk header of the file
    (about a second for a 13 GB file on a local disk) and for QuickTime
    reading the track's sample tables.

    .. code-block:: python
        :caption: Example

        clip = core.bs.VideoSource('tape.avi')
        clip = vsfieldkit.annotate_dv_metadata(clip, 'tape.avi')

    Properties are prefixed with ``DV``. Those that aren't recorded for a
    frame are left unset. Some notable ones:

    ``DVTimecode`` (``str``), ``DVTimecodeFrames`` (``int``), ``DVDropFrame``
        Title time code from the subcode area, rendered as ``HH:MM:SS:FF``
        or ``HH:MM:SS;FF`` for drop-frame. Drop frame only exists in 60-field
        systems, so ``DVDropFrame`` is only set when the system is known from
        the VAUX source pack. Without it, the time code is rendered
        non-drop-frame.

    ``DVTimecodeDiscontinuity``, ``DVTimecodeColorFrame``
        Flags recorded alongside the title time code. Which one is recorded
        depends on whether the time code has user bits.
        ``DVTimecodeDiscontinuity`` is ``1`` when a recording discontinuity
        exists earlier on the tape. ``DVTimecodeColorFrame`` is the SMPTE/EBU
        colour frame flag.

    ``DVBinaryGroups``
        The 8 title time code user bits groups as comma-separated values.

    ``DVRecordingBinaryGroups``
        The 8 user bits groups of the VAUX recording time as comma-separated
        values.

    ``DVAcquisitionRate``, ``DVPulldownSlot``, ``DVAdvancedPulldown``
        24p-capable camcorders like the Panasonic AG-DVX100 series and Canon
        XL2 use the VAUX recording time user bits to tag the acquisition rate
        (24, 30, or 60) and, in 24p modes, each frame's slot (0-4) in the
        pulldown cycle. This is a vendor convention rather than part of
        IEC 61834. In 24p, ``DVAdvancedPulldown`` is ``1`` when the user bits
        flag 24p Advanced (2:3:3:2) and ``0`` for 24p standard (2:3:2:3).
        This flag has only been verified on the Panasonic AG-DVX100B. Other
        24p camcorders may not set it, and would then report ``0`` for 24p
        Advanced too. It isn't used by
        :py:func:`vsfieldkit.detect_dv_pulldown`, which relies on the
        compressed video instead.

    ``DVRecordingDate``, ``DVRecordingTime``, ``DVRecordingTZOffset``, ``DVRecordingDST``
        When the recording was made, per the camcorder's clock. The time zone
        offset is in minutes from UTC, not including daylight saving time.

    ``DVSource``, ``DVSystem``, ``DVColor``, ``DVTVChannel``, ``DVColorFrameID``
        From the VAUX source pack. ``DVSystem`` is ``525/60``, ``625/50``,
        ``1125/60`` or ``1250/50``.

    ``DVDisplayMode``, ``DVInterlaced``, ``DVBothFields``, ``DVFirstField``, ``DVFrameChange``, ``DVStillField``, ``DVRecordingStart``, ``DVGenre``
        From the VAUX source control pack.

    ``DVIrisFStop``, ``DVIris``, ``DVAutoExposure``, ``DVAGCLevel``, ``DVWhiteBalance``, ``DVWhiteBalanceLighting``, ``DVFocusMode``, ``DVFocusPositionCM``
        From the consumer camera 1 pack. ``DVIris`` is set instead of
        ``DVIrisFStop`` for a closed iris or one under F1.0.

    ``DVFocalLengthMM``, ``DVElectronicZoomFactor``, ``DVElectronicZoomEnabled``, ``DVImageStabilizer``, ``DVVerticalPanningSpeed``, ``DVHorizontalPanningSpeed``
        From the consumer camera 2 pack. The focal length is the 35 mm film
        equivalent. Panning speeds are in lines and pixels per field, negative
        when opposite to the scanning direction. 30 and 124 stand for faster
        than 29 lines and 122 pixels per field.

    ``DVShutterSPD``, ``DVShutterSpeed``
        Consumer shutter speed as a number of horizontal line periods and, for
        525/60 and 625/50, in seconds.

    Other camera packs (e.g. ``DVLensIrisFStop``, ``DVLensFocusPositionCM``, ``DVMasterGainDB``, ``DVGGamma``, ``DVKneePointMV``, ``DVCameraModel``)
        Where recorded by the camcorder.

    .. _dv-dct-block-properties:

    ``DVFrameDCTBlocks``, ``DVFieldDCTBlocks``
        How many of the frame's DCT blocks were coded in 8-8 (frame) mode and
        in 2-4-8 (field) mode, excluding macroblocks flagged with errors.
        Encoders choose field mode where a block's two fields differ, so this
        reveals which frames mix fields from different moments without
        decoding any pictures. Some encoders never use field mode.

    :param VideoNode clip: Clip decoded from the DV file.

    :param dv_path: Path to the DV file the clip was decoded from. It can be
        raw DV/DIF, DV-AVI (type 1 or 2, including OpenDML and unfinalized
        captures), or QuickTime with a DV video track. Fragmented QuickTime
        files and edit lists aren't supported.

        Point this at the camera-original file. Re-muxing tools may regenerate
        the metadata; FFmpeg's ``dv`` muxer, for example, restarts the time
        code at zero and replaces recording dates with 1970-01-01.

    :param bool strict: When the DV file and clip have a different number of
        frames, metadata is likely misaligned. If ``True``, this raises an
        error. Otherwise, a warning is issued and metadata is applied
        best-effort.

    :param bool colorimetry: DV doesn't signal colorimetry, so source plugins
        leave the ``_Matrix``, ``_Primaries``, and ``_Transfer`` properties
        unspecified and the range unset. If ``True``, the values implied by
        the DV system are filled in where the clip leaves them unset or
        unspecified: ITU-R BT.601 Y′CbCr in limited range, with SMPTE ST 170
        primaries for 525/60 systems or BT.470 System B/G primaries for 625/50
        systems.

.. function:: vsfieldkit.invert_dv_telecine( \
        clip, \
        *, \
        pulldown_pattern=None, \
        cycle_position=None, \
        tff=None \
    ) -> VideoNode

    Restores the original progressive frames from interlaced DV recorded by a
    camcorder in a pulled-down progressive mode, such as 24p (2:3:2:3) or 24p
    Advanced (2:3:3:2) over 60i.

    Unlike field-matching inverse telecine, no picture analysis is done. DV
    camcorders lock the pulldown cadence to time code, with the first frame of
    each cycle on non-drop-frame time codes ending in 0 or 5, and some also
    record each frame's position in the cycle in the user bits of their VAUX
    recording time.
    Given the cycle position of the first frame, the pattern alone determines
    which fields belong together.

    Where an original frame's fields share an interlaced frame, that frame is
    passed through as-is, even if one of its fields is a repeat. Camcorders
    code these frames as progressive pairs. Other original frames are woven
    from the two interlaced frames they span. With 2:3:3:2, every original
    frame is passed through intact and every split frame is dropped.

    .. code-block:: python
        :caption: Example

        clip = core.bs.VideoSource('dvx100_24pa.avi')
        clip = vsfieldkit.annotate_dv_metadata(clip, 'dvx100_24pa.avi')
        film = vsfieldkit.invert_dv_telecine(clip)

    Output frames carry the properties of the earlier source frame they were
    made from, marked progressive, along with a ``DVPulldownPattern``
    property naming the pattern that was inverted: the value of the
    matching :py:class:`~vsfieldkit.PulldownPattern` member if there is one
    (e.g. ``2:3:2:3`` for ``2:3``), otherwise its shortest whole-cycle
    spelling.

    When source frames carry the camcorder's pulldown slots in their user
    bits (``DVPulldownSlot``), ``DVPulldownMismatch`` is set to ``1`` on
    output frames made from a source frame whose slot doesn't fit the
    position used, otherwise ``0``. Slots count from the A frame of 2:3:2:3
    or 2:3:3:2 and are mapped to rotated spellings such as ``3:2:3:2``;
    other patterns aren't checked. Mismatches indicate a cadence break like
    a recording discontinuity or dropped capture frames, or a wrong
    ``cycle_position``. The property isn't set on output frames whose source
    frames carry no user-bit slots: time code may not be locked to the
    cadence, so it isn't trusted to judge individual frames. On clips
    without user bits, a cadence break may therefore go unsignalled. When
    the clip has ``DVFieldDCTBlocks`` properties and ``cycle_position``
    isn't supplied, the field DCT checks described under
    ``cycle_position`` warn about or reject some breaks, but not all. Since
    the cadence is fixed for the whole clip, split a clip with cadence
    breaks into segments first and process each one.

    Slots are assumed to count from the A frame, as on the Panasonic
    AG-DVX100B. A camcorder whose slots were consistently offset from its
    cadence would have every frame flagged.

    ``_Combed`` is set to the same value, so tools that act on it, like
    :py:func:`vsfieldkit.group_by_combed` or a deinterlacer applied to
    combed frames only, can treat off-cadence frames as suspect. It marks
    frames that may be combed because their fields' origins are unknown, not
    combing measured in the picture. Any ``_Combed`` on the source frames is
    removed, as it doesn't describe the output.

    :param VideoNode clip: Interlaced DV clip, typically from
        :py:func:`vsfieldkit.annotate_dv_metadata`.

    :param typing.Union[str, PulldownPattern, None] pulldown_pattern: The
        pattern the camcorder recorded with, in the same form accepted by
        :py:func:`vsfieldkit.telecine`. Panasonic and Canon camcorders call
        2:3:2:3 (:py:attr:`~vsfieldkit.PulldownPattern.NTSC_FILM_PULLDOWN`)
        "24p" or "24p Standard" and 2:3:3:2
        (:py:attr:`~vsfieldkit.PulldownPattern.ADVANCED_PULLDOWN`) "24p
        Advanced" or "24pA". Only some camcorders' metadata distinguishes
        them (see ``DVAdvancedPulldown``). If not supplied, the pattern is
        detected with :py:func:`vsfieldkit.detect_dv_pulldown`, which also
        determines the cycle position if needed. When a pattern is supplied
        without ``cycle_position`` and the clip has ``DVFieldDCTBlocks``
        properties, a pattern contradicted by where field DCT occurs in the
        compressed stream gets a warning naming the pattern that fits
        instead. Otherwise a wrong pattern isn't detected, and isn't marked
        by ``DVPulldownMismatch``, which only checks the cycle position.

    :param int cycle_position: Position of the clip's first frame in the
        interlaced pulldown cycle, where ``0`` is the frame holding both fields
        of the first original frame in the pattern (the "A" frame). If not
        supplied, for 24p camcorder cadences (2:3:2:3 and 2:3:3:2, in any
        rotation) it's inferred from the ``DVPulldownSlot`` property or from
        the ``DVTimecodeFrames`` property when ``DVDropFrame`` is ``0``,
        within the first frames of the clip, preferring user-bit slots over
        time code. When the clip has ``DVFieldDCTBlocks`` properties, that is
        checked against where field DCT occurs in runs of frames sampled
        across the clip (several hundred frames are fetched), which wins if
        they disagree, with a warning. With a cadence break in the clip, the
        position that fits most of the sampled frames is used when the
        smaller part is small enough for the rest to fit clearly. Otherwise,
        with a supplied ``pulldown_pattern``, the position falls back to the
        metadata, with a warning when field DCT clearly fits the pattern at
        no single position (a cadence break, noise or natively interlaced
        video) or fits another pattern better (which a break can also
        cause, e.g. a one-frame break in 2:3:3:2 resembles 2:3:2:3);
        without one, detection fails with an error or picks a pattern
        that fits (possibly the wrong one). Not needed for patterns where each
        interlaced frame holds one original frame, like ``2`` or ``2:2``.

    :param bool tff: Whether the clip is top field first. If not supplied,
        taken from the first frame's ``_FieldBased`` property, falling back to
        bottom field first as DV is.

.. function:: vsfieldkit.detect_dv_pulldown( \
        clip, \
        *, \
        cycle_position=None, \
        candidates=(NTSC_FILM_PULLDOWN, ADVANCED_PULLDOWN) \
    ) -> Tuple[Union[str, PulldownPattern], int]

    Determines which pulldown pattern a DV camcorder recorded with and the
    clip's position in the pulldown cycle, returning both. The pattern is
    returned as given in ``candidates``.

    Camcorders code frames whose fields come from the same original frame as
    progressive pairs, using field DCT only in the frames that mix fields
    from two original frames, and only where there's motion. 2:3:2:3 has two
    such split frames in a row in each cycle, while 2:3:3:2 has one. This
    compares the average ``DVFieldDCTBlocks`` (see
    :ref:`DV DCT block properties <dv-dct-block-properties>`) at each position
    in the cycle, sampled in runs across the clip, against the split frames of
    each candidate pattern.

    The cycle position comes from DV metadata when available, as with
    :py:func:`vsfieldkit.invert_dv_telecine`. Otherwise, or if the metadata
    disagrees with where field DCT occurs in the compressed stream, the
    position is found from that instead, so detection works even where
    re-muxing has regenerated the time code.

    Detection fails with an error when no candidate fits clearly, such as for
    natively interlaced video (field DCT in every frame), progressive video
    (little or no field DCT), clips with too little motion, or video from
    encoders that never use field DCT.

    :param VideoNode clip: Interlaced DV clip from
        :py:func:`vsfieldkit.annotate_dv_metadata`.

    :param int cycle_position: Known position of the clip's first frame in
        the pulldown cycle, if any.

    :param candidates: Pulldown patterns to consider, as a sequence or a
        single pattern. Must be pulled-down patterns with split frames.
        Patterns describing the same cadence (e.g. ``2:3`` and ``2:3:2:3``)
        are considered once.

.. function:: vsfieldkit.resample_pal_dv_chroma( \
        clip, \
        format=None, \
        chroma_location='left', \
        *, \
        kernel=core.resize.Spline36, \
        dither_type='random', \
        **resize_kwargs \
    ) -> VideoNode

    Resamples the 4:2:0 chroma of DV for 625-line systems (PAL DV) to a
    Y′CbCr format with conventional chroma siting.

    Per IEC 61834-2 Figure 25, PAL DV samples chroma line-sequentially
    within each field. For each chroma row j of a field, Cr is taken from
    luma field line 2j (luma field lines 0, 2, 4…) and Cb from luma field
    line 2j + 1 (luma field lines 1, 3, 5…), both co-sited horizontally with
    the left luma sample of each pair. No single ``_ChromaLocation``
    describes this, so source plugins tag the clip ``top_left``. Resampling
    by that tag misplaces Cb by two luma frame lines in the top field and
    one in the bottom field, and Cr by one luma frame line in the bottom
    field. This splits each chroma plane into its fields and resamples them
    from their true locations instead. Chroma is always treated as
    field-sampled, as DV codes it, even when the content is progressive, and
    temporal field order doesn't affect the result. Subsampled output
    follows the standard interlaced chroma siting of ITU-T H.273 (ISO/IEC
    23091-2), which zimg uses, where each field's chroma sits at alternate
    rows of the progressive siting (e.g. ``left`` chroma at 1/4 and 3/4 of
    the way between luma field lines in the top and bottom fields
    respectively), so it reads back correctly in other tools.

    Apply this before other chroma processing. Functions like
    :py:func:`vsfieldkit.resample_as_progressive` assume conventional
    siting, so they don't preserve DV's stagger in a recoverable way.

    Luma is passed through untouched aside from any bit depth change, and the
    output has the same dimensions as the input.

    .. code-block:: python
        :caption: Example

        clip = core.bs.VideoSource('pal_tape.dv')
        clip = vsfieldkit.resample_pal_dv_chroma(clip, vs.YUV422P10)

    :param VideoNode clip: PAL DV clip in a Y′CbCr 4:2:0 format. The frame
        height must be divisible by 4.

    :param FormatSpecifier format: Y′CbCr format to produce. Defaults to the
        clip's format, producing conventionally-sited 4:2:0. Convert the
        result afterwards for other color families like RGB.

    :param chroma_location: Siting of the output chroma, if subsampled. One of
        ``'left'``, ``'center'``, ``'top_left'``, ``'top'``,
        ``'bottom_left'``, ``'bottom'`` or a
        :py:class:`vapoursynth.ChromaLocation`.

    :param Resizer kernel: Resizer with the same signature as the
        ``core.resize`` functions, used on each field of each chroma plane.

    :param str dither_type: Dithering to use when reducing bit depth.
        Resampling happens in floating point.

    :param resize_kwargs: Additional arguments for the kernel, such as
        ``filter_param_a``.

Output
^^^^^^
.. function:: vsfieldkit.output_frame_inferred_y4m( \
        clip, \
        fileobj, \
        progress_update=None, \ 
        prefetch=0, \
        backlog=-1 \
        )

    Similar to :py:meth:`VideoNode.output`, writes raw video data to the given
    file object. The output is decorated with YUV4MPEG2 headers based on the
    clip format and the first frame’s properties.

    This allows the script itself to provide video output. While potentially
    slower than using vspipe, vspipe as of writing does not supply y4m headers
    based on frame properties, so does not communicate interlacing,
    :abbr:`SAR (Sample Aspect Ratio)`, or chroma siting metadata to the
    receiving file or pipe. This function will include those if they are
    present in the first frame's properties and if they're supported by the
    YUV4MPEG2 specification.

    This is ultimately a hack that wraps an underlying call to
    :py:meth:`VideoNode.output`.

    .. code-block:: python
        :caption: Example

        if __name__ in ('__vapoursynth__', '__vspreview__'):
            # e.g. vspipe or vspreview
            clip.set_output(0)
        elif __name__ == '__main__':
            # Script run directly by a Python interpreter
            vsfieldkit.output_frame_inferred_y4m(clip, sys.stdout)

    :param VideoNode clip: Video clip to output.

    :param typing.IO fileobj: Stream or file-like object. Either stdout,
        stderr, or an object supporting binary writes. 

    :param progress_update: A callback taking in the amount
        of outputted frames and the number of total frames in the clip.

    :type progress_update: typing.Callable[[int, int], None]

    :param int prefetch: Used for debugging the underlying
        :py:meth:`VideoNode.output` call.

    :param int backlog: Used for debugging the underlying
        :py:meth:`VideoNode.output` call.

Utility
^^^^^^^
.. autofunction:: vsfieldkit.annotate_bobbed_fields(clip, original_clip, tff, prop='OriginalField') -> VideoNode

.. autofunction:: vsfieldkit.double(clip) -> VideoNode

.. function:: vsfieldkit.group_by_combed( \
        clip \
    ) -> Iterator[Tuple[Union[bool, None], VideoNode]]

    Assuming the passed-in clip was processed by a filter that performs
    comb detection, this splits the clip into segments based on whether they
    are combed or not. The values it generates are True, False, or ``None`` if
    it was marked combed, not combed, or not marked as well as the segment of
    the clip. This does not have any built-in comb detection.

    This function requests rendered frames and blocks until it gets them. If
    not needing to remove frames, splice additional frames, or analyze frames,
    consider using :py:func:`std.FrameEval` or :py:func:`std.ModifyFrame`
    instead for simple comb-based frame replacements.

    .. code-block:: python
        :caption: Example

        progressive_clips = []
        detelecined = tivtc.TFM(clip, PP=1)
        for combed, segment in vsfieldkit.group_by_combed(detelecined):
            if combed:
                progressive_clips.append(
                    havsfunc.QTGMC(segment, TFF=False)
                )
            else:
                progressive_clips.append(
                    tivtc.TDecimate(segment, tff=False)
                )
        vs.core.std.Splice(progressive_clips).set_output()

.. function:: vsfieldkit.group_by_field_order( \
        clip \
    ) -> Iterator[Tuple[Union[FieldBased, None], VideoNode]]

    Generates field orders and clips from the passed in clip split up by
    changes in field order. Field order is expressed as a
    :py:class:`FieldBased` enumeration or ``None`` if field order is not
    applicable or not available.

    This function requests rendered frames and blocks until it gets them. If
    not needing to remove frames, splice additional frames, or analyze frames,
    consider using :py:func:`std.FrameEval` or :py:func:`std.ModifyFrame`
    instead for simple field-order-based frame replacements.

    .. code-block:: python
        :caption: Example

        progressive_clips = []
        for order, segment in vsfieldkit.group_by_field_order(clip):
            if order == vs.FIELD_TOP:
                progressive_clips.append(
                    havsfunc.QTGMC(segment, TFF=True)
                )
            elif order == vs.FIELD_BOTTOM:
                progressive_clips.append(
                    havsfunc.QTGMC(segment, TFF=False)
                )
            elif order == vs.PROGRESSIVE:
                progressive_clips.append(
                    vsfieldkit.double(segment)
                )
        vs.core.std.Splice(progressive_clips).set_output()

Types
^^^^^

.. autoclass:: vsfieldkit.ChromaSubsampleScanning
    :members:
    :undoc-members:

.. autoclass:: vsfieldkit.InterlacedScanPostProcessor
    :members:
    :undoc-members:

.. autoclass:: vsfieldkit.InterlacingFilter
    :members:
    :undoc-members:

.. autoclass:: vsfieldkit.PulldownPattern
    :members:
    :undoc-members:

.. autoclass:: vsfieldkit.Factor

.. autoclass:: vsfieldkit.Resizer

.. autoclass:: vsfieldkit.VerticalTemporalKernel

Resampling Kernels
------------------
These are mostly for use as arguments to vsfieldkit's functions, but they all
can be used directly by calling them as you would any of the kernels found in
vapoursynth's built-in resize module.

.. autofunction:: vsfieldkit.kernels.resample_chroma_with_bicubic
.. autofunction:: vsfieldkit.kernels.resample_chroma_with_bilinear
.. autofunction:: vsfieldkit.kernels.resample_chroma_with_lanczos
.. autofunction:: vsfieldkit.kernels.resample_chroma_with_spline16
.. autofunction:: vsfieldkit.kernels.resample_chroma_with_spline36
.. autofunction:: vsfieldkit.kernels.resample_chroma_with_spline64
.. autofunction:: vsfieldkit.kernels.prepare_nnedi3_chroma_upsampler
