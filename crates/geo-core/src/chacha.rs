//! ChaCha20 keystream as used by the SIMD-0675 reorder PRNG.
//!
//! Original ChaCha20 layout: 64-bit block counter in state words 12 and 13,
//! 64-bit nonce in words 14 and 15 (zero here), 32-byte key in words 4..12.
//! The stream is consumed as little-endian `u64` words, which is what
//! Firedancer's `fd_chacha_rng_ulong` returns and what `rand_chacha`'s
//! `ChaCha20Rng` produces for `next_u64`.

const SIGMA: [u32; 4] = [0x6170_7865, 0x3320_646e, 0x7962_2d32, 0x6b20_6574];

#[inline(always)]
fn quarter_round(s: &mut [u32; 16], a: usize, b: usize, c: usize, d: usize) {
    s[a] = s[a].wrapping_add(s[b]);
    s[d] = (s[d] ^ s[a]).rotate_left(16);
    s[c] = s[c].wrapping_add(s[d]);
    s[b] = (s[b] ^ s[c]).rotate_left(12);
    s[a] = s[a].wrapping_add(s[b]);
    s[d] = (s[d] ^ s[a]).rotate_left(8);
    s[c] = s[c].wrapping_add(s[d]);
    s[b] = (s[b] ^ s[c]).rotate_left(7);
}

fn block(key: &[u32; 8], counter: u64, out: &mut [u8; 64]) {
    let mut init = [0u32; 16];
    init[..4].copy_from_slice(&SIGMA);
    init[4..12].copy_from_slice(key);
    init[12] = counter as u32;
    init[13] = (counter >> 32) as u32;
    // words 14 and 15 are the nonce, fixed to zero by the spec.

    let mut s = init;
    for _ in 0..10 {
        quarter_round(&mut s, 0, 4, 8, 12);
        quarter_round(&mut s, 1, 5, 9, 13);
        quarter_round(&mut s, 2, 6, 10, 14);
        quarter_round(&mut s, 3, 7, 11, 15);
        quarter_round(&mut s, 0, 5, 10, 15);
        quarter_round(&mut s, 1, 6, 11, 12);
        quarter_round(&mut s, 2, 7, 8, 13);
        quarter_round(&mut s, 3, 4, 9, 14);
    }
    for i in 0..16 {
        out[i * 4..i * 4 + 4].copy_from_slice(&s[i].wrapping_add(init[i]).to_le_bytes());
    }
}

/// ChaCha20 keystream, read one little-endian `u64` at a time.
pub struct ChaCha20 {
    key: [u32; 8],
    counter: u64,
    block: [u8; 64],
    pos: usize,
}

impl ChaCha20 {
    pub fn new(key: [u8; 32]) -> Self {
        let mut k = [0u32; 8];
        for (i, w) in k.iter_mut().enumerate() {
            *w = u32::from_le_bytes([key[4 * i], key[4 * i + 1], key[4 * i + 2], key[4 * i + 3]]);
        }
        Self {
            key: k,
            counter: 0,
            block: [0u8; 64],
            pos: 64,
        }
    }

    /// Next 64-bit word of the keystream, little-endian.
    pub fn next_u64(&mut self) -> u64 {
        if self.pos == 64 {
            block(&self.key, self.counter, &mut self.block);
            self.counter += 1;
            self.pos = 0;
        }
        let p = &self.block[self.pos..self.pos + 8];
        self.pos += 8;
        u64::from_le_bytes([p[0], p[1], p[2], p[3], p[4], p[5], p[6], p[7]])
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn block_is_deterministic_and_counter_dependent() {
        let key = [7u8; 32];
        let mut k = [0u32; 8];
        for (i, w) in k.iter_mut().enumerate() {
            *w = u32::from_le_bytes([key[4 * i], key[4 * i + 1], key[4 * i + 2], key[4 * i + 3]]);
        }
        let mut a = [0u8; 64];
        let mut b = [0u8; 64];
        let mut c = [0u8; 64];
        block(&k, 0, &mut a);
        block(&k, 0, &mut b);
        block(&k, 1, &mut c);
        assert_eq!(a, b);
        assert_ne!(a, c);
        assert_ne!(a[..8], [0u8; 8]);
    }
}
