"""DS2 reference calculations. Results are estimates, not verified game internals.

Rules/data provenance and uncertainty: docs/breeding.md.
Local horses use stable IDs, avoiding accidental crosses for duplicate display names.
"""
from collections import defaultdict

FACTORS = ['短距離', '速力', 'パワー', '底力', '長距離', 'ダート', '丈夫さ', '早熟型', '晩成型', '堅実さ', '気性難']


class Engine:
    def __init__(self, records, catalog):
        self.horses = {h['id']: h for h in records}
        self.data = catalog
        self.master = {h['NAME']: h for h in catalog['stallion'] + catalog['broodmare']}
        self.factors = {h['NAME']: h.get('CROSS', [0] * 11) for h in catalog['ancestor']}
        self.pairs = {(h['FATHER'], h['MOTHER']) for h in catalog['kotta'] if h.get('FATHER') and h.get('MOTHER')}
        self.nicks = {(h['FATHER'], h['MOTHER']): int(h['NIX']) for h in catalog['nix']}
        self.cache = {}

    def profile(self, hid):
        if hid in self.cache:
            return self.cache[hid]
        if hid is None:
            return {'nodes': [None] * 32, 'om': '????', 'mi': '????', 'small': '', 'missing': ['未登録の親']}
        if hid.startswith('catalog:'):
            name = hid[8:]
            record = self.master[name]
            return self.master_profile(record)
        h = self.horses[hid]
        source = h.get('source_name', '')
        if source and source in self.master:
            result = self.master_profile(self.master[source])
        elif h['sire_id'] or h['dam_id']:
            father, mother = self.profile(h['sire_id']), self.profile(h['dam_id'])
            nodes = [None] * 32
            nodes[1] = 'local:' + hid
            for index in range(2, 32):
                # Remove the first path bit after the binary-tree root.
                bits = bin(index)[3:]
                side = father if bits[0] == '0' else mother
                nodes[index] = side['nodes'][int('1' + bits[1:], 2)]
            f, m = father['om'], mother['om']
            # Reference tool's late-generation sire-line exceptions.
            f0 = 'f' if father.get('name') == 'オグリキャップ' else f[0]
            m0 = 'f' if mother.get('name') == 'オグリキャップ' else m[0]
            result = {'nodes': nodes, 'om': f0 + f[2] + m0 + m[2], 'mi': f[1] + f[3] + m[1] + m[3],
                      'small': father['small'], 'missing': sorted(set(father['missing'] + mother['missing'])), 'name': h['name']}
        else:
            result = {'nodes': [None, 'local:' + hid] + [None] * 30, 'om': '????', 'mi': '????', 'small': '', 'missing': [h['name']], 'name': h['name']}
        self.cache[hid] = result
        return result

    @staticmethod
    def master_profile(record):
        return {'nodes': [None, record['NAME']] + record['ANCESTOR'], 'om': record.get('OMOSHIRO') or '????',
                'mi': record.get('MIGOTO') or '????', 'small': record.get('SYSTEM_LITTELE', ''), 'missing': [], 'name': record['NAME']}

    def display(self, key):
        return self.horses[key[6:]]['name'] if key.startswith('local:') else key

    def factor_values(self, key):
        if key.startswith('local:'):
            h = self.horses[key[6:]]
            if not h.get('factors_known'):
                return None
            selected = h.get('factors', '').split(',')
            return [int(f in selected) for f in FACTORS]
        # The site's ancestor master includes factorless horses; absence stays unknown.
        return self.factors.get(key)

    def evaluate(self, sire_id, dam_id, long_weight=1):
        sire, dam = self.profile(sire_id), self.profile(dam_id)
        profiles = [sire, dam]
        complete = all(all(p['nodes'][1:]) for p in profiles)
        occurrences = []
        for p in profiles:
            found = defaultdict(list)
            for index, name in enumerate(p['nodes'][1:], 1):
                if name:
                    found[name].append(index)
            occurrences.append(found)
        common = set(occurrences[0]) & set(occurrences[1])
        crosses, danger_near = [], False
        for name in sorted(common):
            positions = [side[name] for side in occurrences]
            gens = [[n.bit_length() for n in side] for side in positions]
            if 1 in gens[0] + gens[1] or (2 in gens[0] and 2 in gens[1]):
                danger_near = True
            # Suppress an older cross only if ALL paths pass through the SAME nearer common horse.
            shared_cover = None
            for p, side in zip(profiles, positions):
                for n in side:
                    covering = set()
                    n //= 2
                    while n >= 2:
                        ancestor = p['nodes'][n]
                        if ancestor in common and ancestor != name:
                            covering.add(ancestor)
                        n //= 2
                    shared_cover = covering if shared_cover is None else shared_cover & covering
            if shared_cover:
                continue
            crosses.append({'name': self.display(name), 'father': sorted(gens[0]), 'mother': sorted(gens[1]),
                            'effects': [f for f, enabled in zip(FACTORS, self.factor_values(name) or []) if enabled]})
        blood = min(1, sum(2 ** -g for c in crosses for g in c['father'] + c['mother']))
        dangerous = True if danger_near or blood >= .6 else False if complete else None
        known_om = all(len(p['om']) == 4 and all('a' <= x <= 'o' for x in p['om']) for p in profiles)
        known_mi = all(len(code) == 4 and all('a' <= x <= 'o' for x in code) for code in [sire['mi'], dam['om']])
        omoshiro = len(set(sire['om'] + dam['om'])) >= 7 if known_om else None
        migoto = set(sire['mi']) == set(dam['om']) if known_mi else None
        candidates = sorted((a, b) for a in set(sire['nodes'][2:16]) if a for b in set(dam['nodes'][2:16]) if b and (a, b) in self.pairs)
        exception = sire.get('name') == 'オグリキャップ' and dam.get('name') in ['シークレットコード', 'コスモチェーロ', 'プリティカリーナ', 'ベルベットローブ', 'カルティカ', 'サビアーレ']
        kotta = False if dangerous else bool(candidates or exception) if dangerous is False else None
        # No negative claim when the required pedigree is missing.
        if not complete and not dangerous:
            kotta = None
        speed = stamina = power = 0
        unknown = []
        for name in sorted(set(sire['nodes'][1:] + dam['nodes'][1:]) - {None, ''}):
            flags = self.factor_values(name)
            if flags is None:
                unknown.append(self.display(name)); continue
            speed += 2 * int(flags[0]) + int(flags[1])
            stamina += long_weight * int(flags[4]) + int(flags[3]) - int(flags[0])
            power += int(flags[2])
        return {'sire_id': sire_id, 'dam_id': dam_id, 'sire_name': sire.get('name'), 'dam_name': dam.get('name'),
                'omoshiro': omoshiro, 'migoto': migoto, 'kotta': kotta, 'dangerous': dangerous,
                'nicks': self.nicks.get((sire['small'], dam['small']), 0) if sire['small'] and dam['small'] else None,
                'nitro': {'speed': speed, 'stamina': stamina, 'power': power, 'complete': complete and not unknown},
                'blood': round(blood * 100, 3), 'crosses': crosses, 'kotta_pairs': candidates,
                'kotta_exception': bool(exception), 'missing': sorted(set(sire['missing'] + dam['missing'])),
                'unknown_factors': unknown, 'pedigree_complete': complete, 'long_weight': long_weight}

    def pedigree_tree(self, hid, depth=5):
        source_ids = {h['source_name']: h['id'] for h in self.horses.values() if h.get('source_name')}
        def local_tree(local_id, remaining):
            if not local_id:
                return None
            h = self.horses[local_id]
            if h.get('source_name') in self.master:
                node = master_tree(self.master[h['source_name']], 1, remaining)
                node.update(id=local_id, name=h['name'], sex=h['sex'])
                return node
            return {'id': local_id, 'name': h['name'], 'sex': h['sex'],
                    'father': local_tree(h['sire_id'], remaining - 1) if remaining else None,
                    'mother': local_tree(h['dam_id'], remaining - 1) if remaining else None}
        def master_tree(record, position, remaining):
            if position >= 32:
                return None
            name = record['NAME'] if position == 1 else record['ANCESTOR'][position - 2]
            if not name:
                return None
            if position != 1 and name in self.master:
                return master_tree(self.master[name], 1, remaining)
            return {'id': source_ids.get(name), 'name': name, 'sex': '牡' if position % 2 == 0 else '牝' if position > 1 else '不明',
                    'father': master_tree(record, position * 2, remaining - 1) if remaining else None,
                    'mother': master_tree(record, position * 2 + 1, remaining - 1) if remaining else None}
        return local_tree(hid, depth)
