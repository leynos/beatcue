Feature: Real-I/O walking skeleton
  BeatCue can probe a real video, sample one frame, and write a one-cue
  WebVTT file through its domain, application, and adapter boundaries.

  @media_tools
  Scenario: Real tools turn a generated video into a one-cue WebVTT file
    Given a generated solid-colour video of rgb(51,102,204)
    When the walking skeleton writes cues to "cues.vtt"
    Then "cues.vtt" starts with the WebVTT signature
    And "cues.vtt" contains exactly one cue from "00:00:00.000" to "00:00:00.250"
    And the cue payload has kind "keyframe" and id "cue_000001"
    And the cue payload mean colour is within 12 of rgb(51,102,204)

  Scenario: Shimmed tools exercise the same path without real binaries
    Given a placeholder video file
    And ffprobe is shimmed with the captured solid-colour document
    And ffmpeg is shimmed to write a 64 by 48 frame of rgb(49,100,201)
    When the walking skeleton writes cues to "cues.vtt"
    Then "cues.vtt" matches the walking-skeleton snapshot

  Scenario: A missing ffprobe fails before any output is written
    Given a placeholder video file
    And no ffprobe executable is on the PATH
    When the walking skeleton writes cues to "cues.vtt"
    Then the run fails with a command-unavailable error naming "ffprobe"
    And "cues.vtt" does not exist

  @media_tools
  Scenario: A non-media file is rejected by the real probe
    Given a text file disguised as "not-media.mp4"
    When the walking skeleton writes cues to "cues.vtt"
    Then the run fails with a media-probe error that reports exit status 1
    And "cues.vtt" does not exist
