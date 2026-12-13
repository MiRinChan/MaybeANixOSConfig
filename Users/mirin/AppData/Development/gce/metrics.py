import json
import sys
import os
import subprocess

def parse(data, seconds):
    counters = dict(line.split() for line in data.splitlines() if len(line.split()) == 2)
    hit = int(counters['direct_cache_hit']) + int(counters['preprocessed_cache_hit'])
    miss = int(counters['cache_miss'])
    return dict(direct_hits=int(counters['direct_cache_hit']),
                preprocessed_hits=int(counters['preprocessed_cache_hit']),
                bad_input_file=int(counters.get('bad_input_file',0)),
                preprocessor_error=int(counters.get('preprocessor_error',0)),
                hits=hit, misses=miss, hit_rate=hit / max(1, hit+miss),
                cache_bytes=int(counters['cache_size_kibibyte'])*1024, build_seconds=int(seconds))

if __name__ == '__main__':
    from pathlib import Path
    stats=parse(sys.stdin.read(), sys.argv[1])
    # Raw restored files do not populate ccache's disk usage counters.
    if os.environ.get('CCACHE_DIR'):
        stats['ccache_reported_bytes']=stats['cache_bytes']
        stats['cache_bytes']=int(subprocess.check_output(
            ['du','-s','-B1','--',os.environ['CCACHE_DIR']]).split()[0])
    if len(sys.argv)>2:
        stats['timing']=json.loads(Path(sys.argv[2]).read_text())
    print(json.dumps(stats))
