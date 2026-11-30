//! Snapshot files: schema 1 (implicit, no `schema` field) and schema 2.
//!
//! Schema 1: `{epoch, validators: [{key, group?, stake, location}], base}`,
//! where `key` is the validator identity and `group` an optional entity name.
//!
//! Schema 2: `{schema: 2, epoch, location_mode, validators: [{key, identity,
//! stake, location, groups: {operator, hosting, family, country, metro, ...}}],
//! base, meta}`, where `key` is the vote account and `identity` the node key.
//!
//! Both load into one [`Snapshot`]: a missing `identity` means `key` is the
//! identity, a schema 1 `group` is stored as `groups["group"]`, and any group
//! value that is absent or null is simply not stored (the validator is then its
//! own singleton entity for that grouping, never merged with other unknowns).

use std::collections::BTreeMap;

use serde::Deserialize;

#[derive(Debug, Deserialize)]
struct RawSnapshot {
    #[serde(default)]
    schema: Option<u32>,
    epoch: u64,
    #[serde(default)]
    location_mode: Option<String>,
    validators: Vec<RawValidator>,
    #[serde(default)]
    base: Vec<u32>,
}

#[derive(Debug, Deserialize)]
struct RawValidator {
    key: String,
    #[serde(default)]
    identity: Option<String>,
    #[serde(default)]
    group: Option<String>,
    #[serde(default)]
    groups: Option<BTreeMap<String, serde_json::Value>>,
    stake: u64,
    location: [i32; 3],
}

#[derive(Debug)]
pub struct Snapshot {
    pub epoch: u64,
    pub location_mode: Option<String>,
    /// Validators in the order the base schedule indexes them.
    pub validators: Vec<SnapshotValidator>,
    /// `base[i]` is an index into `validators`; empty when the file has none.
    pub base: Vec<u32>,
}

#[derive(Debug, Clone)]
pub struct SnapshotValidator {
    /// Vote account (schema 2) or identity (schema 1); unique in the snapshot.
    pub key: String,
    /// Node identity; equals `key` when the file does not say otherwise.
    pub identity: String,
    pub stake: u64,
    /// Earth-centered, Earth-fixed meters, as registered by SIMD-0674.
    pub location: [i32; 3],
    /// Grouping name to entity name. Absent keys are unknown.
    pub groups: BTreeMap<String, String>,
}

impl Snapshot {
    pub fn parse(raw: &str) -> Result<Snapshot, String> {
        let r: RawSnapshot = serde_json::from_str(raw).map_err(|e| e.to_string())?;
        match r.schema {
            None | Some(1) | Some(2) => {}
            Some(s) => return Err(format!("unsupported snapshot schema {s}")),
        }
        let validators = r
            .validators
            .into_iter()
            .map(|v| {
                let mut groups = BTreeMap::new();
                if let Some(g) = v.groups {
                    for (name, val) in g {
                        if let Some(s) = val.as_str() {
                            groups.insert(name, s.to_string());
                        }
                    }
                }
                if let Some(g) = v.group {
                    groups.insert("group".to_string(), g);
                }
                SnapshotValidator {
                    identity: v.identity.unwrap_or_else(|| v.key.clone()),
                    key: v.key,
                    stake: v.stake,
                    location: v.location,
                    groups,
                }
            })
            .collect();
        Ok(Snapshot {
            epoch: r.epoch,
            location_mode: r.location_mode,
            validators,
            base: r.base,
        })
    }

    /// Reject a snapshot that cannot produce a meaningful schedule. The
    /// crate's arithmetic is only free of overflow on SIMD-0674-valid
    /// locations, and a zero-stake validator would divide the radius target by
    /// an undefined total.
    pub fn validate(&self) -> Result<(), String> {
        if self.validators.is_empty() {
            return Err("no validators".into());
        }
        let mut seen = std::collections::BTreeSet::new();
        for (i, v) in self.validators.iter().enumerate() {
            if !seen.insert(v.key.as_str()) {
                return Err(format!("validator {i}: duplicate key {}", v.key));
            }
        }
        let mut total = 0u64;
        for (i, v) in self.validators.iter().enumerate() {
            if v.stake == 0 {
                return Err(format!("validator {i} ({}) has zero stake", v.key));
            }
            total = total
                .checked_add(v.stake)
                .ok_or_else(|| "total stake overflows u64".to_string())?;
            let loc = geo_core::Location::new(v.location[0], v.location[1], v.location[2]);
            if !geo_core::is_valid_location(&loc) {
                return Err(format!("validator {i} ({}) has an invalid location", v.key));
            }
        }
        for (w, &l) in self.base.iter().enumerate() {
            if l as usize >= self.validators.len() {
                return Err(format!("window {w} refers to validator {l}, out of range"));
            }
        }
        Ok(())
    }
}

/// Decode a base58 string into exactly 32 bytes (a Solana public key).
pub fn b58_decode32(s: &str) -> Option<[u8; 32]> {
    const ALPHA: &[u8] = b"123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";
    if s.is_empty() || s.len() > 44 {
        return None;
    }
    let mut n = [0u8; 32]; // big-endian
    for c in s.bytes() {
        let mut carry = ALPHA.iter().position(|&a| a == c)? as u32;
        for b in n.iter_mut().rev() {
            carry += *b as u32 * 58;
            *b = carry as u8;
            carry >>= 8;
        }
        if carry != 0 {
            return None;
        }
    }
    // Leading '1's must account for exactly the leading zero bytes.
    let ones = s.bytes().take_while(|&c| c == b'1').count();
    let zeros = n.iter().take_while(|&&b| b == 0).count();
    (ones == zeros).then_some(n)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn b58_roundtrip_known_keys() {
        // The system program is 32 zero bytes: 32 ones.
        assert_eq!(b58_decode32(&"1".repeat(32)), Some([0u8; 32]));
        assert_eq!(b58_decode32("a"), None);
        assert_eq!(b58_decode32("0OIl"), None);
        let k = b58_decode32("SysvarC1ock11111111111111111111111111111111").unwrap();
        assert_eq!(k[0], 0x06);
    }

    #[test]
    fn schema_versions() {
        let v1 = r#"{"epoch":1,"validators":[{"key":"a","group":"g","stake":1,"location":[1,2,3]},{"key":"b","group":null,"stake":1,"location":[1,2,3]}],"base":[0]}"#;
        let s = Snapshot::parse(v1).unwrap();
        assert_eq!(s.validators[0].identity, "a");
        assert_eq!(s.validators[0].groups["group"], "g");
        assert!(s.validators[1].groups.is_empty());

        let v2 = r#"{"schema":2,"epoch":2,"location_mode":"ip","validators":[{"key":"v","identity":"i","stake":5,"location":[1,2,3],"groups":{"operator":"op","hosting":null,"family":"Jito","country":"FR","operator_src":"x"}}],"base":[0],"meta":{"a":1}}"#;
        let s = Snapshot::parse(v2).unwrap();
        let v = &s.validators[0];
        assert_eq!((v.key.as_str(), v.identity.as_str()), ("v", "i"));
        assert_eq!(v.groups["operator"], "op");
        assert!(!v.groups.contains_key("hosting"));
        assert_eq!(s.location_mode.as_deref(), Some("ip"));
        assert!(Snapshot::parse(r#"{"schema":3,"epoch":1,"validators":[]}"#).is_err());
    }
}
