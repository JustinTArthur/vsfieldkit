# vsfieldkit
Collection of functions for working with interlaced content in
[VapourSynth](http://www.vapoursynth.com/). Most functions don't have any 
external dependencies.

Included functions:  
`vsfieldkit.annotate_bobbed_fields(clip, original_clip)`  
`vsfieldkit.annotate_dv_metadata(clip, dv_path)`  
`vsfieldkit.assume_bff(clip)`  
`vsfieldkit.assume_progressive(clip)`  
`vsfieldkit.assume_tff(clip)`  
`vsfieldkit.bob(clip)`  
`vsfieldkit.detect_dv_pulldown(clip)`  
`vsfieldkit.double(clip)`  
`vsfieldkit.fill_analog_frame_ends(clip)`
(requires FillBorders and either ContinuityFixer or EdgeFixer plugins)  
`vsfieldkit.group_by_combed(clip)`  
`vsfieldkit.group_by_field_order(clip)`  
`vsfieldkit.interlace(clip)`  
`vsfieldkit.invert_dv_telecine(clip)`  
`vsfieldkit.resample_as_progressive(clip)`  
`vsfieldkit.resample_pal_dv_chroma(clip)`  
`vsfieldkit.scan_interlaced(clip)`  
`vsfieldkit.telecine(clip)`  
`vsfieldkit.upsample_as_progressive(clip)`  
`vsfieldkit.weave_fields(clip)`

See [the documentation](https://vsfieldkit.justinarthur.com/) for more information.
