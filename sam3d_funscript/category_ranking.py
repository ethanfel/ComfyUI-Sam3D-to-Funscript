"""Choose one destination; weighted tag support is not a probability."""
import math


def tag_support(tag):
    if 'score' in tag:
        return .5 + math.atan(tag['score'] / 5) / math.pi, 'Civitai score'
    if 'upVotes' in tag or 'downVotes' in tag:
        return .5 + math.atan((tag.get('upVotes', 0)-abs(tag.get('downVotes', 0))) / 5) / math.pi, 'Civitai votes'
    return .5, 'Tag match; no Civitai score'


def rank_matches(matches, tag_details, *, tag_counts=None, tagged_clips=0):
    # A child supersedes its parent unless it opted out of inherited words.
    leaves = [match for match in matches if not any(
        other['path'].casefold().startswith(match['path'].casefold()+'/')
        and bool(other['evidence']['phrases']) >= bool(match['evidence']['phrases'])
        for other in matches)]
    for match in leaves:
        # The chain has already passed every requirement. Keep inherited evidence,
        # counting each tag/phrase once even if several levels require it.
        evidence = match['evidence']
        support = [dict(name=name, weight=round(tag_support(tag_details.get(name, {}))[0], 6),
                        basis=tag_support(tag_details.get(name, {}))[1],
                        **{key:tag_details[name][key] for key in ('score','upVotes','downVotes') if key in tag_details.get(name,{})})
                   for name in sorted(set(evidence['tags']))]
        # Compare support within the same word-match priority level. Unmatched
        # alternatives and repeated transcript words add nothing.
        tag_score = math.sqrt(sum(tag['weight'] ** 2 for tag in support))
        word_score = .75 * math.sqrt(len(set(evidence['phrases'])))
        state_score = .25 if evidence['speech_state'] else 0
        duration_score = .25 if 'duration' in evidence else 0
        match['rank_score'] = round(tag_score + word_score + state_score + duration_score, 6)
        evidence['tag_support'] = support
        evidence['ranking'] = dict(tags=round(tag_score, 6), words=round(word_score, 6), speech_state=state_score,duration=duration_score)
        specificity = 0
        if tag_counts is not None and tagged_clips:
            for tag in support:
                tag.update(library_count=tag_counts.get(tag['name'], 0), library_total=tagged_clips)
            weight = sum(tag['weight'] for tag in support)
            if weight:
                specificity = sum(tag['weight'] * math.log((tagged_clips+1)/(tag['library_count']+1)) for tag in support) / weight
        evidence['ranking']['specificity'] = round(specificity, 6)
    leaves.sort(key=lambda match:(not bool(match['evidence']['phrases']), -match['rank_score'], match['path'].casefold()))
    # Equally supported rules need a distinction between common appearance tags
    # and tags that identify a smaller part of this library. Stronger votes and
    # word-match priority still decide before this tiebreaker.
    tied = [match for match in leaves if bool(match['evidence']['phrases']) == bool(leaves[0]['evidence']['phrases'])
            and leaves[0]['rank_score']-match['rank_score']<.025] if leaves else []
    tied.sort(key=lambda match:(-match['evidence']['ranking']['specificity'], -match['rank_score'], match['path'].casefold()))
    leaves[:len(tied)] = tied
    ambiguous = len(tied)>1 and tied[0]['evidence']['ranking']['specificity']-tied[1]['evidence']['ranking']['specificity']<.05
    if len(tied)>1 and not ambiguous: tied[0]['evidence']['ranking']['tiebreak'] = 'rarer_tags'
    for index, match in enumerate(leaves): match['recommended'] = index==0 and not ambiguous
    return leaves, ambiguous
