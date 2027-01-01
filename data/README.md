# Bundled sample data

The sample data is included so the system can be demonstrated immediately,
with **no internet connection**.

## `corpus/sample_corpus.tsv`

30,000 normalized Gujarati word frequencies derived from Gujarati Wikipedia
via [`kartikm/gu-wordlist`](https://github.com/kartikm/gu-wordlist)
(`wikipedia-frequency.tsv`). Wikipedia text is available under the CC BY-SA
licenses applicable at the time of writing; see the upstream repository for
details. Known spelling errors listed in `typo_exclusions.txt` were removed so
that the spec's examples behave as documented, and class-9 valid homophones
(e.g. ફલ / ફળ) were kept.

## `catalog/sample_catalog.json`

1,660 searchable documents:

- `doc-001` … `doc-060`: short, hand-written Gujarati articles covering the
  example words from the specification.
- `w-00001` … `w-01600`: one-word "word card" documents for popular Gujarati
  words, used as unambiguous targets during synthetic evaluation.

## `typo_exclusions.txt`

Demo-only exclusion list of typo forms from the spec's section 7 left column.
You can delete or ignore this file when using your own corpus.

`scripts/prepare_sample_data.py` documents how the bundled files were
generated from the upstream word-frequency list (only needed when regenerating
the sample data; never run during normal use).
