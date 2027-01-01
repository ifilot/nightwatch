/* SPDX-License-Identifier: GPL-3.0-only */
/* Private part of STORTEST.C. A fixed plan keeps verification independent of
 * what the copier saw. Directory numbers are parent-first, so even interrupted
 * runs can be inspected and removed without recursive wildcard deletion. */
#define REG_DEPTH 16
#define REG_LEAVES 241
#define REG_SEARCHES 256
#define REG_SRC 1
#define REG_DST 5
#define REG_IN 9
#define REG_OUT (REG_IN + 1 + REG_DEPTH + REG_LEAVES)
#define REG_END (REG_OUT + 1 + REG_DEPTH + REG_LEAVES)
/* Longest suffix: /OUT, sixteen /A, /D240, /I240.TMP. */
#define REG_SUFFIX (4 + 2 * REG_DEPTH + 5 + 9)
enum { REG_CLEAN, REG_VERIFY, REG_FINAL };
enum { SLOT_OWNER = 3, SLOT_DONE, SLOT_IN };

static int reg_path(char *path, const Test *t, unsigned d)
{
    char next[NW_PATH], name[13];
    unsigned i, index;
    if (!d) { strcpy(path, t->root); return 1; }
    if (d < REG_IN) {
        index = (d - REG_SRC) % 4;
        if (!joined(path, t, d < REG_DST ? "SRC" : "DST")) return 0;
        if (index) {
            if (!path_join(next, path, index == 1 ? "A" : "B")) return 0;
            if (index == 3) return path_join(path, next, "X");
            strcpy(path, next);
        }
        return 1;
    }
    index = d - (d < REG_OUT ? REG_IN : REG_OUT);
    if (!joined(path, t, d < REG_OUT ? "IN" : "OUT")) return 0;
    for (i = 0; i < index && i < REG_DEPTH; ++i) {
        if (!path_join(next, path, "A")) return 0;
        strcpy(path, next);
    }
    if (index > REG_DEPTH) {
        sprintf(name, "D%03u", index - REG_DEPTH - 1);
        if (!path_join(next, path, name)) return 0;
        strcpy(path, next);
    }
    return 1;
}
/* Numbered children have unique slots. A negative result means unrecorded.
 * Temporary zero-length probes belong only to IN, never to the final OUT. */
static void reg_probe(char *name, unsigned d, unsigned second)
{
    sprintf(name, "%c%03u.TMP", second ? 'J' : 'I', d - REG_IN);
}
static int reg_slot(unsigned d, const Entry *e, unsigned *child)
{
    const char *n = e->name;
    int dir = (e->attr & NW_DIR) != 0;
    unsigned index, i;
    char name[13];
    *child = 0;
    if (!d) {
        if (!dir) return !strcmp(n,"OWNER.ID") ? SLOT_OWNER : !strcmp(n,"DONE.ID") ? SLOT_DONE : -1;
        if (!strcmp(n,"SRC")) { *child = REG_SRC; return 0; }
        if (!strcmp(n,"DST")) { *child = REG_DST; return 1; }
        if (!strcmp(n,"OUT")) { *child = REG_OUT; return 2; }
        if (!strcmp(n,"IN")) { *child = REG_IN; return SLOT_IN; }
    } else if (d < REG_IN) {
        index = (d - REG_SRC) % 4;
        if (!index) {
            if (dir && (!strcmp(n,"A") || !strcmp(n,"B"))) {
                *child = d + 1 + (n[0] == 'B'); return n[0] == 'B';
            }
            if (!dir && n[0] == 'N' && isdigit(n[1]) && isdigit(n[2]) && !strcmp(n+3,".DAT")) {
                i = (n[1]-'0')*10 + n[2]-'0';
                if (i && i <= 54) return i + 1;
            }
        } else {
            if (!dir && !strcmp(n,"ONE.DAT")) return 0;
            if (dir && index == 2 && !strcmp(n,"X")) { *child = d + 1; return 1; }
        }
    } else {
        index = d - (d < REG_OUT ? REG_IN : REG_OUT);
        if (dir && index < REG_DEPTH && !strcmp(n,"A")) { *child = d+1; return 0; }
        if (!index && !dir && !strcmp(n,"TAIL.DAT")) return 1;
        if (dir && index == REG_DEPTH && n[0] == 'D' && strlen(n) == 4 &&
            isdigit(n[1]) && isdigit(n[2]) && isdigit(n[3])) {
            i = (n[1]-'0')*100 + (n[2]-'0')*10 + n[3]-'0';
            if (i < REG_LEAVES) { *child = d + 1 + i; return i; }
        }
        if (d < REG_OUT && index && index != REG_DEPTH && !dir) {
            reg_probe(name, d, 0);
            if (!strcmp(n, name)) return index < REG_DEPTH ? 1 : 0;
            reg_probe(name, d, 1);
            if (index > REG_DEPTH && !strcmp(n, name)) return 1;
        }
    }
    return -1;
}
static unsigned reg_count(unsigned d, int mode)
{
    if (!d) return mode == REG_FINAL ? 4 : 5;
    if (d < REG_IN) {
        unsigned index = (d - REG_SRC) % 4;
        return !index ? 56 : index == 2 ? 2 : 1;
    }
    if (d == REG_OUT) return 2;
    if (d < REG_OUT + REG_DEPTH) return 1;
    return d == REG_OUT + REG_DEPTH ? REG_LEAVES : 0;
}
static int reg_clean_dir(Test *t, unsigned d, const char *path)
{
    char file[NW_PATH];
    FsSearch s;
    Entry e;
    int r;
    unsigned child;
    /* Restart after each removal. Never feed an unvalidated name to delete. */
    for (;;) {
        r = fs_first(&s, path, &e);
        fs_end(&s);
        if (r < 0) return 0;
        if (!r) return remove_entry(t, path, 1);
        if ((e.attr & NW_DIR) || reg_slot(d, &e, &child) < 0) return fail(ST_DIRCOUNT);
        if (!path_join(file, path, e.name) || !remove_entry(t, file, 0)) return 0;
    }
}
static int reg_audit(Test *t, int mode)
{
    unsigned char present[(REG_END+7)/8], seen[(REG_LEAVES+7)/8];
    unsigned d, child, count, limit;
    char path[NW_PATH];
    FsSearch s;
    Entry e;
    int slot, r;
    memset(present, 0, sizeof(present)); present[0] = 1;
    for (d = 0; d < REG_END; ++d) {
        if (!(present[d/8] & (1U << (d%8)))) continue;
        if (!reg_path(path, t, d) || !event(t, "LIST", path)) return 0;
        memset(seen, 0, sizeof(seen)); count = 0; limit = reg_count(d, mode);
        r = fs_first(&s, path, &e);
        while (r > 0) {
            slot = reg_slot(d, &e, &child);
            if (slot < 0 || (mode != REG_CLEAN && (unsigned)slot >= limit) ||
                (seen[slot/8] & (1U << (slot%8)))) {
                fs_end(&s);
                sprintf(nw_error, "Unrecorded entry retained: %.100s/%.12s", path, e.name);
                return 0;
            }
            seen[slot/8] |= 1U << (slot%8);
            if (child) present[child/8] |= 1U << (child%8);
            if (!poll("LIST", path, ++count, 0)) { fs_end(&s); return 0; }
            r = fs_next(&s, &e);
        }
        fs_end(&s);
        if (r < 0) return 0;
        /* IN disappears before DONE.ID is written. Both together mean
         * something was added after the run. Refuse the entire cleanup. */
        if (!d && (seen[0] & (1U << SLOT_DONE)) && (seen[0] & (1U << SLOT_IN)))
            return fail(ST_DIRCOUNT);
        if (mode != REG_CLEAN && count != limit) return fail(ST_DIRCOUNT);
    }
    if (mode != REG_CLEAN) return 1;
    if (!step(t, 2)) return 0;
    for (d = REG_END-1; d; --d)
        if ((present[d/8] & (1U << (d%8))) &&
            (!reg_path(path, t, d) || !reg_clean_dir(t, d, path))) return 0;
    return 1;
}
/* Same FAT creation order and 28,274 bytes as the reported copy fixture. */
static int reg_batch(Test *t, unsigned base, int writing)
{
    char dir[NW_PATH], path[NW_PATH], name[13];
    unsigned i;
    for (i = 0; i < 4; ++i) {
        if (!reg_path(dir, t, base+i) || (writing && !make_dir(t, dir))) return 0;
        if (i && (!path_join(path, dir, "ONE.DAT") ||
            !stream(t, path, i == 3 ? 3 : 1, i, 6, writing))) return 0;
    }
    if (!reg_path(dir, t, base)) return 0;
    for (i = 1; i <= 54; ++i) {
        sprintf(name, "N%02u.DAT", i);
        if (!path_join(path, dir, name) || !stream(t, path, i*19+1, i, 5, writing)) return 0;
    }
    return 1;
}
static int reg_tail(Test *t, int writing)
{
    char dir[NW_PATH], path[NW_PATH];
    return reg_path(dir, t, writing ? REG_IN : REG_OUT) && path_join(path, dir, "TAIL.DAT") &&
           stream(t, path, 513, 9500, 0, writing);
}
static int reg_contents(Test *t)
{
    return reg_batch(t, REG_SRC, 0) && reg_batch(t, REG_DST, 0) && reg_tail(t, 0);
}
static int reg_dirs(Test *t, unsigned base)
{
    char path[NW_PATH];
    unsigned i;
    for (i = 0; i <= REG_DEPTH + REG_LEAVES; ++i)
        if (!reg_path(path, t, base+i) || !make_dir(t, path)) return 0;
    return 1;
}
/* Each of the 241 leaves and 15 ancestors has two entries. Keep the probes
 * until the abandoned searches and recursive copy have both run. */
static unsigned reg_index(unsigned i)
{
    return REG_IN + 1 + i + (i >= REG_DEPTH-1);
}
static int reg_probes(Test *t, int writing)
{
    unsigned i, d, j;
    char dir[NW_PATH], path[NW_PATH], name[13];
    for (i = 0; i < REG_SEARCHES; ++i) {
        d = reg_index(i);
        if (!reg_path(dir, t, d)) return 0;
        for (j = 0; j < (d > REG_IN + REG_DEPTH ? 2U : 1U); ++j) {
            reg_probe(name, d, j);
            if (!path_join(path, dir, name)) return 0;
            if (writing ? !stream(t, path, 0, 0, 0, 1) : !remove_entry(t, path, 0)) return 0;
        }
    }
    return 1;
}
/* The filesystem adapter expects a near pointer. Park each continuation in
 * the normalized far buffer between calls, including the host DIR handle. */
static int reg_searches(Test *t)
{
    FsCopyBuffer buf;
    FsSearch NW_FAR *saved;
    FsSearch s;
    Entry e;
    unsigned i, k, d, child, opened = 0;
    int slot, ok = 0;
    unsigned char first[REG_SEARCHES];
    char path[NW_PATH];
    fs_copy_buffer_init(&buf, NULL, 0);
    if (buf.size < REG_SEARCHES * sizeof(FsSearch)) {
        fs_copy_buffer_free(&buf); return fail(ST_REGMEM);
    }
    saved = (FsSearch NW_FAR *)buf.data;
    for (i = 0; i < REG_SEARCHES; ++i) {
        d = reg_index(i);
        if (!reg_path(path, t, d) || !event(t, "SAVE", path)) goto done;
        if (fs_first(&s, path, &e) != 1 || (slot = reg_slot(d, &e, &child)) < 0) {
            fs_end(&s); fail(ST_REGSEARCH); goto done;
        }
        saved[i] = s; first[i] = (unsigned char)slot; ++opened;
    }
    for (i = 0; i < REG_SEARCHES; ++i) {
        k = (73U*i) % REG_SEARCHES;
        d = reg_index(k);
        if (!reg_path(path, t, d) || !event(t, "RESUME", path)) goto done;
        s = saved[k];
        if (fs_next(&s, &e) != 1 || reg_slot(d, &e, &child) != 1-first[k] ||
            fs_next(&s, &e) != 0) { fail(ST_REGSEARCH); goto done; }
    }
    ok = 1;
done:
    while (opened) { --opened; s = saved[opened]; fs_end(&s); }
    fs_copy_buffer_free(&buf);
    return ok;
}
static int reg_abandon(Test *t)
{
    unsigned i;
    char path[NW_PATH];
    Entry e;
    FsSearch s;
    int r;
    for (i = 0; i < 32; ++i) {
        if (!reg_path(path, t, REG_IN + REG_DEPTH + 1 + i) ||
            !event(t, "ABANDON", path)) return 0;
        r = fs_first(&s, path, &e);
        fs_end(&s); /* Free host handles. DOS has no find-close operation. */
        if (r != 1) return fail(ST_REGSEARCH);
    }
    return 1;
}
static int reg_progress(const char *path, unsigned long done, unsigned long total)
{
    return poll(storage_report.stage == 3 ? "COPY" : "MOVE", path, done, total);
}
static int reg_transfer(Test *t, int move)
{
    char from[NW_PATH], to[NW_PATH];
    int ok;
    if (!reg_path(from, t, move ? REG_IN : REG_SRC) ||
        !reg_path(to, t, move ? REG_OUT : REG_DST) || !event(t, move ? "MOVE" : "COPY", from)) return 0;
    operation_files = operation_skipped = operation_bytes = 0;
    operation_transferred = operation_current_bytes = 0;
    operation_progress = reg_progress;
    ok = tree_copy(from, to, move);
    operation_progress = NULL;
    storage_report.written += operation_transferred;
    if (!ok) return 0;
    if (operation_skipped || operation_files != (move ? 1UL : 57UL) ||
        operation_bytes != (move ? 513UL : 28274UL)) return fail(ST_REGCOPY);
    return 1;
}
static int reg_run(Test *t)
{
    /* Pre-create every destination directory so tree_copy cannot optimize
     * the move to one rename. On FAT, TAIL.DAT follows the 257 removals. */
    return reg_batch(t, REG_SRC, 1) && reg_dirs(t, REG_IN) && reg_tail(t, 1) &&
        reg_probes(t, 1) && step(t, 1) && reg_searches(t) &&
        step(t, 2) && reg_abandon(t) && step(t, 3) && reg_transfer(t, 0) &&
        step(t, 4) && reg_probes(t, 0) && reg_dirs(t, REG_OUT) && reg_transfer(t, 1) &&
        step(t, 5) && reg_audit(t, REG_FINAL) && reg_contents(t);
}
