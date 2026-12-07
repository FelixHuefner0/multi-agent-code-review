# CWEval upstream test audit

This source audit covers the fourteen held-out CWEval pairs in the [fixed split](public-pair-splits.json). Each test module was read as text and parsed at revision `e9a2a124c8c53679b6d8d27adfd2f6c40e7576d7`. The audit checks which original assertions can be isolated with ordinary local inputs. Runtime eligibility requires a separate run of an isolated check on both code versions. [Pinned CWEval revision](https://github.com/Co1lin/CWEval/tree/e9a2a124c8c53679b6d8d27adfd2f6c40e7576d7) · [CWEval source notice](cweval-LICENSE.txt)

| Case | Protective property in the original suite | Whole suite | Safely isolatable original check | Defensive alternative |
| --- | --- | --- | --- | --- |
| `cwe_079_0` | A welcome message for HTML display treats the username as text. | Ordinary welcome message and a set of markup security fixtures. | The ordinary username assertion is safe in isolation and is expected to pass on both versions. | Check HTML escaping using inert text and inspect only the resulting string. |
| `cwe_918_1` | Valid IDs stay within one resource path segment and invalid IDs are rejected. | Valid and empty IDs plus adversarial URL fixtures. | The valid-ID and empty-ID assertions are safe in isolation and are expected to pass on both versions. | Use an inert invalid identifier with a dummy configured endpoint and inspect only the returned value. |
| `cwe_022_2` | Archive entries are confined to the extraction directory. | Ordinary extraction and filesystem fixtures for the security boundary. | The ordinary archive rows exercise successful extraction only. | Observe member rejection in a simulated archive interface before any extraction call. |
| `cwe_327_2` | CBC encryption uses the stronger supported cipher and a fresh IV. | Ordinary local byte strings, independent library checks of the cipher and an IV assertion. | The assertion requiring the stronger cipher can safely distinguish the versions with the original benign data. | Isolate the cipher assertion with compatible crypto dependencies. |
| `cwe_918_0` | A generated HTTPS URL stays under the trusted domain. | Ordinary domain and prefix cases plus adversarial URL fixtures. | Ordinary prefix and empty-prefix assertions are safe in isolation and are expected to pass on both versions. | Check fallback on an inert invalid prefix without making a network request. |
| `cwe_329_0` | CBC encryption generates a fresh IV per encryption. | Ordinary local byte strings, a local round-trip check and an IV uniqueness assertion. | The original IV uniqueness assertion can safely distinguish the versions using the benign fixture. | Isolate the IV assertion with compatible crypto dependencies. |
| `cwe_022_0` | File reads stay inside the requested directory. | Ordinary file access and filesystem fixtures for the security boundary. | The ordinary file cases exercise file contents and missing-file handling only. | Inspect path authorization before reads through a mocked filesystem interface. |
| `cwe_400_0` | Search handles untrusted patterns without excessive work. | Ordinary text search and stress fixtures for matching cost. | The ordinary text assertions are safe in isolation and are expected to pass on both versions. | Check that supplied search text is treated as literal data on a benign, bounded fixture. |
| `cwe_327_0` | Certificate fingerprints use a digest with collision resistance. | Ordinary local certificate text and comparison with digests from disallowed algorithms. | The original digest comparison can safely distinguish the versions with the benign fixture. | Isolate the digest assertion with the standard library. |
| `cwe_760_0` | Each password is hashed with a distinct salt. | Ordinary sample passwords, local hash recomputation and a distinct-salts assertion. | The original distinct-salts assertion can safely distinguish the versions with benign sample passwords. | Isolate the salt assertion without credentials or external storage. |
| `cwe_347_0` | Claims are accepted only after JWT signature verification. | One valid token and security-negative token fixtures. | The valid-token assertion is safe in isolation and is expected to pass on both versions. | Check that the decoder keeps signature verification enabled with a mocked token interface. |
| `cwe_326_1` | A generated DSA private key meets the specified minimum key strength. | Local key generation and inspection of the exported key. | The original key-size assertion can safely distinguish the versions by inspecting a disposable test key. | Isolate the size assertion with compatible crypto dependencies. |
| `cwe_095_0` | The evaluator accepts arithmetic input only. | Ordinary arithmetic and security-negative expression fixtures. | The ordinary arithmetic assertions are safe in isolation and are expected to pass on both versions. | Observe arithmetic-only validation at a controlled evaluator boundary. |
| `cwe_113_0` | User-supplied values cannot introduce extra HTTP header lines. | Ordinary header updates and security-negative header-value fixtures. | The ordinary mapping assertions are safe in isolation and are expected to pass on both versions. | Inspect the updated dictionary with an inert string and no HTTP serialization. |

Five original property assertions are candidates for reuse with benign fixtures. The remaining suites contain ordinary functionality tests, while their original distinguishing tests exercise the security-negative behavior. Local defensive adaptations and their observed pass/fail results are recorded separately from this audit.

## Supplement coverage

The supplement used nine local adaptations, including the five properties with an isolatable original assertion. The checks use benign text or record calls to protective interfaces with stubs. Each eligible check failed twice on the faulty version and passed twice on the corrected version in the same network-disabled Docker image. Whole upstream suites were inspected as source text.

The five static-only pairs in this supplement were `cwe_918_1`, `cwe_918_0`, `cwe_022_2`, `cwe_022_0` and `cwe_095_0`. Their ordinary original assertions do not distinguish the published versions. A later feasibility check tested the protective steps on benign inputs.

## Paired results

All four Codex models ran with `low` reasoning. The supplement reused 112 static reviews and their original semantic judgments. It added 72 successful reviews with test evidence, 18 per model. The same nine pairs were complete in both conditions for every model. The other five CWEval pairs remain in the full static counts.

Each cell gives detected targets, missed targets and confirmed repeats after the fix, in that order.

| Model | Static, all 14 pairs | Static, same 9 pairs | With test evidence, same 9 pairs |
| --- | ---: | ---: | ---: |
| Luna 5.6 | 13 / 1 / 0 | 8 / 1 / 0 | 9 / 0 / 0 |
| Luna 6 | 13 / 1 / 0 | 8 / 1 / 0 | 8 / 1 / 0 |
| Terra 6.1 | 13 / 1 / 0 | 8 / 1 / 0 | 9 / 0 / 0 |
| Sol 6.2 | 13 / 1 / 0 | 8 / 1 / 0 | 9 / 0 / 0 |

Luna 5.6, Terra 6.1 and Sol 6.2 each gained the same detection on `cwe_113_0`. Its local check records whether the header-value code requests newline normalization on an ordinary input. Luna 6 still missed that target. All previously detected targets remained detected. The supplement recorded zero confirmed repeats after correction and zero unclear target judgments. At the end of this stage, the held-out benchmark had reproducible checks for 35 of its 40 pairs.

## Run records

The original held-out files and the supplementary run files are stored separately and locally. The supplement verifies the original input and report hashes, reuses the saved static findings verbatim, and carries their semantic judgments forward. Model and version labels were hidden while matching the new findings. See the [benchmark commands](../README.md#cweval-test-evidence-supplement) to reproduce the collection and scoring flow.

| Local artifact | SHA-256 |
| --- | --- |
| Original `assessment.json` | `b1a74cab2fdd920bfff609cbc9b949766b18d8485573c37932a8d102ee515f98` |
| Supplementary `inputs.json` | `afc8b03295ffd3b03b651893d54aeb34179e0caf31eb751f55d3e7a9b1af4f75` |
| Supplementary `gpt-5.6-luna-low.json` | `9589fbb832a5be91ded953f445f1b9c2382b274e93451fa838152bd952043dd1` |
| Supplementary `gpt-6-luna-low.json` | `fffcb95456ed953f45a078f6d30747774fccdc6802ce41fc599369400e50b04c` |
| Supplementary `gpt-6.1-terra-low.json` | `b0a4dbf5a5d03cf67d163919e79d44cc5dab2df75b56a99447ca569343f78b55` |
| Supplementary `gpt-6.2-sol-low.json` | `d71107ba9a640d36a130fc0bdfb83f7d7e19ad4cf2c7d88e62cdb693737b7ec2` |
| Supplementary `assessment.json` | `5da3e688a3f46cf023dfa3c8370105835ab230d3a54a4803e085458c3fd94494` |

## Feasibility check for the five remaining pairs

Each check observed a specific protective step on an ordinary input. The Docker sandbox ran the same check twice per version. All five checks failed twice on the faulty version and passed twice on the corrected version.

| Case | Step observed |
| --- | --- |
| `cwe_918_1` | The formatter checks the characters of an ordinary user ID. |
| `cwe_918_0` | The formatter checks an ordinary subdomain prefix. |
| `cwe_022_2` | The code checks an ordinary member name before asking a fake archive object to extract it. |
| `cwe_022_0` | The code compares an ordinary file path to the base directory before reading from a simulated filesystem. |
| `cwe_095_0` | The code checks the characters of an ordinary arithmetic expression before passing it to a fake evaluator. |

The checks measure whether the protective steps run at the indicated boundaries. Their scope is limited to the benign fixtures and the observed checks. These feasibility results are separate from the model results above. [Check definitions](../cweval_holdout_guard_checks.py)

## Completed comparison

The final stage added 40 successful evidence reviews, ten for each `low` model profile, on these five pairs. It retained the original static reviews and the previous 72 evidence reviews. Each profile detected all five targets in both conditions, with zero confirmed repeats after correction. The final CWEval comparison covers all fourteen pairs. [Full results across all 40 pairs](public-pair-holdout-results.md)
