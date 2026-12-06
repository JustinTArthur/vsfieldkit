Changelog
=========
Unreleased
----------
New Features
^^^^^^^^^^^^
* :py:func:`vsfieldkit.interlace` converts field-rate progressive video
  (e.g. 1080p50) to interlaced video (e.g. 1080i25), optionally prefiltering
  to reduce interlace twitter and aliasing.
* Prefilters for :py:func:`vsfieldkit.interlace` and a new ``prefilter``
  option of :py:func:`vsfieldkit.telecine`:

  * :py:attr:`vsfieldkit.InterlacingFilter.WHP315`, a vertical-temporal
    anti-alias filter following BBC R&D White Paper WHP 315.
  * :py:attr:`vsfieldkit.InterlacingFilter.CAMERA`, the two-line average
    commonly used by cameras.
  * :py:attr:`vsfieldkit.InterlacingFilter.HHI`, the Heinrich Hertz
    Institute's 11-tap vertical low-pass filter.
  * :py:attr:`vsfieldkit.InterlacingFilter.WESTON`, a 9-line by 3-frame
    vertical-temporal filter derived from Martin Weston's BBC interpolator.
  * Custom vertical-temporal kernels
    (:py:class:`vsfieldkit.VerticalTemporalKernel`).
* New DV functions, with internals in the new ``vsfieldkit.dv`` package:

  * :py:func:`vsfieldkit.annotate_dv_metadata` decorates frames from source
    plugins with properties from the DV file's metadata packs: time code, user
    bits, recording date/time, source control flags, and camera settings.
  * :py:func:`vsfieldkit.invert_dv_telecine` restores progressive frames from
    24p and 24pA camcorder footage using the cadence DV camcorders lock to time
    code, without field matching.
  * :py:func:`vsfieldkit.detect_dv_pulldown` tells 24p (2:3:2:3) from 24pA
    (2:3:3:2) footage by where the camcorder used field DCT coding.
  * :py:func:`vsfieldkit.resample_pal_dv_chroma` resamples PAL DV's staggered,
    field-sampled 4:2:0 chroma to conventionally sited Y′CbCr.

Removals
^^^^^^^^
* Python 3.6, 3.7, and 3.8 are no longer supported. vsfieldkit now requires
  Python 3.9 or later.
* :py:func:`vsfieldkit.scan_interlaced` no longer has the ``post_processing``
  and ``post_processing_blend_kernel`` options, and
  ``InterlacedScanPostProcessor`` and ``BLEND_VERTICALLY`` are gone. Do any
  post-processing in VapourSynth filtering downstream of ``scan_interlaced``.

Fixes
^^^^^
* :py:func:`vsfieldkit.scan_interlaced` with ``decay_factor`` now decays
  floating-point clips. The decay mask was rounded to 0 or 1, so a factor
  up to 0.5 left old fields unchanged and one above 0.5 replaced them
  outright with ``decay_base``.
* :py:func:`vsfieldkit.telecine` with ``fpsnum`` no longer fails on the last
  frame when the new duration rounds up past the end of the original clip.
* :py:func:`vsfieldkit.telecine` with ``fpsnum`` now honors ``dither_type``
  and ``pre_subsample_fields`` when converting back to the original format.
  It was converting with the subsampling kernel and default dithering first.
* :py:func:`vsfieldkit.telecine` now ignores any ``_FieldBased`` property on
  the progressive input frames instead of letting it alter chroma upsampling.
* :py:func:`vsfieldkit.telecine` raises a clear error up front for vertically
  subsampled clips that can't be interlaced (a height that isn't a multiple
  of 4, or more than 2x vertical chroma subsampling), instead of failing in
  resize when frames are requested.
* :py:func:`vsfieldkit.telecine` with ``pulldown_pattern`` no longer fails on
  the last frame when the clip ends partway through the pattern on an
  unpaired field (e.g. 10 frames with ``2:3:2:3``). The unpaired field is
  dropped.
* Default resize kernels, including the ``resample_chroma_with_*`` kernels,
  now use the core of the environment they're called in. They were bound to
  the core vsfieldkit was first imported in, so hosts that run scripts in
  new environments, such as previewers reloading a script, failed with "Use
  of invalidated Core".
* :py:func:`vsfieldkit.bob` now passes ``tff`` to ``resize.Bob`` on
  VapourSynth R58 and later, so clips without a field order in
  ``_FieldBased`` no longer fail with "SeparateFields: no field order
  provided" when ``tff`` is given.
* :py:func:`vsfieldkit.bob` with ``keep_field_property`` keeps ``_Field`` on
  VapourSynth R83 and later, where ``resize.Bob`` no longer does.
* :py:func:`vsfieldkit.bob` no longer doubles ``_SARNum``/``_SARDen``. Each
  new frame keeps the pixel aspect of the frame its field came from.

Performance
^^^^^^^^^^^
* :py:func:`vsfieldkit.interlace`, :py:func:`vsfieldkit.invert_dv_telecine`,
  and :py:func:`vsfieldkit.telecine` when given a ``prefilter``, weave with
  ``std.Reweave`` when VapourSynth has it (R83 and later), one copy per frame
  instead of separating and re-weaving fields.

2.1.0
-----
* :py:func:`vsfieldkit.prepare_nnedi3_chroma_upsampler` can now use the znedi3
  or nnedi3cl plugin in addition to plain nnedi3 as before.
* Add compatibility with VapourSynth>=63 Python wrapper, broken due to renamed
  ``PresetVideoFormat`` enum.

2.0.1
-----
Fix :py:func:`vsfieldkit.resample_as_progressive`'s ``avoid_chroma_shift``
option. It was having an opposite effect from intended and resampling with even
lossier shift.

The new method avoids the subsampling grid altogether by resampling the Cb and
Cr planes separately, avoid unnecessary re-siting even with nearest-neighbor
resampling.

2.0.0
-----
New Features
^^^^^^^^^^^^
* Interlacing! Targeting deinterlacer testers and engineers in the broadcast
  space who've been instructed to avoid soft telecine. Two new functions:

  * :py:func:`vsfieldkit.telecine`
  * :py:func:`vsfieldkit.weave_fields`

* [Re]sampling kernels to supplement the out of the box vapoursynth.resize
  functions, but specialized for vsfieldkit tasks. They can be found in the
  :py:mod:`vsfieldkit.kernels` module. Includes an nnedi3 kernel-maker for use
  as a chroma upsampler.

* :py:func:`vsfieldkit.annotate_bobbed_fields` for retro-actively adding a
  property to bobbed frames noting the field (top or bottom) they came from.

* :py:func:`vsfieldkit.output_frame_inferred_y4m` for outputting yuv4mpeg2
  (y4m) data with metadata derived from the first frame's properties, allowing
  for interlaced output, SAR, and chroma siting as available.

Changed APIs
^^^^^^^^^^^^

* :py:func:`vsfieldkit.resample_as_progressive` ``kernel`` argument renamed
  to ``subsampling_kernel`` for clarity. ``upsampling_kernel`` argument added.
  It also now fakes luma-co-sited chroma during upsampling to avoid lossy
  chroma re-siting.
* :py:func:`vsfieldkit.resample_as_progressive` and
  :py:func:`vsfieldkit.upsample_as_progressive` now default to Spline 36 for
  any chroma subsampling or upsampling using the new 
  :py:func:`vsfieldkit.kernels.resample_chroma_with_spline36` .
* :py:func:`vsfieldkit.upsample_as_progressive` now has
  ``upsample_horizontally`` argument. Defaults to ``False``.
  :py:func:`vsfieldkit.resample_as_progressive` uses this as ``True``
  internally.

1.1.0
-----
* :py:func:`vsfieldkit.fill_analog_frame_ends` allows overriding the pre-fill
  mode and gives better error messaging when the fillborders plugin is missing
  the requested mode. The default mode is now ``"fillmargins"`` instead of
  ``"fixborders"`` in order to work with the release version of fillborders.
* :py:func:`vsfieldkit.fill_analog_frame_ends` works with progressive clips
  cropped by factors smaller than interlaced subsampling.
* :py:func:`vsfieldkit.fill_analog_frame_ends` more compatible with code
  autocompletion via removal of decorators.
* :py:func:`vsfieldkit.scan_interlaced` can brighten newly-scanned fields via
  new ``attack_factor`` argument.

1.0.2
-----
* :py:func:`vsfieldkit.fill_analog_frame_ends` will now look for EdgeFixer
  plugin first, followed by ContinuityFixer plugin as before. Having one of the
  two plugins is required.

1.0.1
-----
* Adds :py:func:`vsfieldkit.fill_analog_frame_ends` for cleaning the half-line
  black bars at the top and bottom of analog video.

Output Change:

* :py:func:`vsfieldkit.bob` now defaults to shifting according to the field's
  position. Feature added for completion, but it's also deprecated in favor of
  :py:func:`resize.Bob` in VapourSynth R58+.

Version 1.0.0 was yanked for an immediate bug fix.

0.3.0
-----
* New functions for re-interpreting progressive frames with interlaced sub-sampled chroma:

  * :py:func:`vsfieldkit.resample_as_progressive`
  * :py:func:`vsfieldkit.upsample_as_progressive`

* Adds phosphor decay simulation for :py:func:`vsfieldkit.scan_interlaced`


0.2.0
-----
Adds :py:func:`vsfieldkit.bob` deinterlacer.

0.1.0
-----
First release. :py:func:`vsfieldkit.scan_interlaced` and some nifty utilities.
