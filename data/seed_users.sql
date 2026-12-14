-- Usuarios de prueba generados automáticamente (prefijos: investigador, semillero, colaborador, usa).
-- Password en texto plano NO se guarda aquí; ver el archivo de credenciales.
INSERT INTO users (id, email, password_hash, display_name, role, created_at, is_active)
SELECT seed.id, seed.email, seed.password_hash, seed.display_name, seed.role,
       seed.created_at::timestamptz, true
FROM (VALUES
    ('a9b74040-cf2e-4018-9d2d-c9d6cd1d1c7d', 'investigador1@atlas.local', '$2b$12$oJA2//vbWTKdGBu34xL8keCXi3QKDJ/z0NWdRhnz3Q9XHB9zo2NhK', 'Investigador 1', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('0792dc4a-2282-4397-8e9b-636c91fe2264', 'investigador2@atlas.local', '$2b$12$1REBR0Zev41BPE0WP815wuy1p809VQ7aWcuff/9PqULIQg4LjSmZW', 'Investigador 2', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('1a2f8f9c-4de3-4c60-93ac-14cb4263af09', 'investigador3@atlas.local', '$2b$12$8LrDbr31tYWwiFQKc52oGuheWOZydvQ5fBImqsMD.G515laTxe81O', 'Investigador 3', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('659c5625-ae91-4624-89d2-317123c65cac', 'investigador4@atlas.local', '$2b$12$IbllwJjzrC6CnHo9rBgbwuALaur69bKuMEn6cWKffAjIlVuLHR9.i', 'Investigador 4', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('5f2a968d-3f99-425e-8537-cfc4d1ea0141', 'semillero1@atlas.local', '$2b$12$TvWDThqX8SUQ4kRXkcRQmuzYPwYMoOYWYznVqdUbxhjewEYVfKSxa', 'Semillero 1', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('4d4881a1-2a9d-49df-958d-1f686fbd66c8', 'semillero2@atlas.local', '$2b$12$rXZaLsVD/oSSeljCprRuRO8ig92gCZsIJIUTC9DWc6shUKZiFHQ5.', 'Semillero 2', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('78048ef1-337c-4e31-a6e9-e6a71b39287c', 'semillero3@atlas.local', '$2b$12$2bb6EjPi2kNp.OR/q8g8kOYX.BfjT.F4yq7Ry5eS3fmgyIH2aNwai', 'Semillero 3', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('f50e1361-5361-4118-a3a0-e2afae33f936', 'semillero4@atlas.local', '$2b$12$gMVuae4bc26ZUuHLGU8KduV4AbUHpRNNfadND8fd6aCuAgWEg/tGS', 'Semillero 4', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('6e8b76d2-1839-426e-a709-f08d46a41ef5', 'semillero5@atlas.local', '$2b$12$cqtBtm6wnVfd0YpT7FtaV.7wej2nP6snUcYcmgH9k1aoCHkzGHkpy', 'Semillero 5', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('21b64622-cbd0-4e65-9dd3-8b7ceeb00b03', 'semillero6@atlas.local', '$2b$12$Jeaay.QqxnM4mGh5xxDMqOYj7ES7TZBp5wlZ7WBoBVykNLDTVbBIC', 'Semillero 6', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('7216b7e1-728e-41a9-b265-26452b524e8b', 'colaborador1@atlas.local', '$2b$12$dS/0ejNT9zl3gpSUH.DYQ.DEZv6hw92yR3sPvb7dmM8.2uoEtWZe6', 'Colaborador 1', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('6f9d7663-81b7-4d93-a2ee-f7a4cff7f5fb', 'colaborador2@atlas.local', '$2b$12$npj2SzIuwT7TY0pcLuI3neqlzGORBEsz2Y6C1MphpHuSZlARzEKFC', 'Colaborador 2', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('ff14002c-03dc-42d1-a3f4-8dfd4c1d5a4d', 'colaborador3@atlas.local', '$2b$12$jLuHLgKxaDF4mD9FMr2mQeCfJTjaGqDtYcCLRM1hMwNcMtB0qVxmW', 'Colaborador 3', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('450beeb2-39ff-4148-bc43-95b1c596ba90', 'colaborador4@atlas.local', '$2b$12$b9ug4jey5cAlhUnLOPXhuOs3fN1e/xFOBE5T0YNB5cNtGLPtWGUCS', 'Colaborador 4', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('8411057a-faae-4d3a-93d1-ebf538385621', 'usa1@atlas.local', '$2b$12$T4ZGrj6dX9bjLbuUomZb7uTyqyaHu/84GsLDa3/kbdoNp4tGGcm7a', 'Usa 1', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('3d10b0f1-c8bf-471d-97d8-d3146fa743cf', 'usa2@atlas.local', '$2b$12$WSaJanMVr2uin9PBiJ7oy.5XMR/ME9HF723.U48mbOu5HzkV1d0Jq', 'Usa 2', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('4ae4366b-860e-4487-ac3f-7141787c5167', 'usa3@atlas.local', '$2b$12$OplmlWCkycf74bLH1ha01ObVmi6ZOlPvztkDG0QQ6Yf4gyZsKvTxm', 'Usa 3', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('88d2b8c3-0578-4579-9ea5-ca333ccc68f9', 'usa4@atlas.local', '$2b$12$TQLc27pQEumeTa9lXTrnpOGQbUyfjmN6V1Atou1W3CGUk0ObmajYK', 'Usa 4', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('72a24777-8d74-47b5-8dc1-9268256e53fd', 'usa5@atlas.local', '$2b$12$581Zhwq6s4J26kn3DNrkieMVoJI4gVBk5.JAfs51tpHgmdyjJ4OjK', 'Usa 5', 'user', '2026-08-21T15:31:07.228109+00:00'),
    ('c5551937-10b3-4e3b-bcd8-4f6cba4af4d7', 'colaborador5@atlas.local', 'v2:$2b$12$VaeoywKlZpq.bBDWNSJi8.OXg6LuRWN38ssQxlO/wXzMhO70rmRsC', 'Colaborador 5', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('30a63c1a-c17e-4dfa-bb09-0993b35adfcc', 'colaborador6@atlas.local', 'v2:$2b$12$sKEiBm/3WwuLbRRTpBpa2e1oZoBY0VvVpbDJScKUI/Ecn6ZASATIy', 'Colaborador 6', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('b60e3003-20dd-4288-9a2a-ed7178878cd6', 'colaborador7@atlas.local', 'v2:$2b$12$0PCS1.doWSnus8QAYNiy9e4uGtY11QfzYHTTWb2Z8aizt3cEHKyi2', 'Colaborador 7', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('dc183a20-cd69-46cf-b3dd-913688ba7ea2', 'colaborador8@atlas.local', 'v2:$2b$12$LzquvLQt/xrsImyufq6b8OIdmMDN98wJjvrKAWbEyabNWkin9h4qe', 'Colaborador 8', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('aa1be4f5-f435-439e-96a3-bc6a6e03df61', 'colaborador9@atlas.local', 'v2:$2b$12$32H8AzGPN7/YOZgX1o89neeji6ryc86c25DCvZAqvG61sps13tWIu', 'Colaborador 9', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('92a97780-e018-4d91-ac7a-93559c45703a', 'colaborador10@atlas.local', 'v2:$2b$12$P5ANkfF2E73O78WbBuaI0eG9yWajoVYSO5UyHNY4QeJquvpukVFK2', 'Colaborador 10', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('fa080a30-3d32-4924-897f-ccf7a9e2c221', 'colaborador11@atlas.local', 'v2:$2b$12$P3GDIFjzH2spKoYgOcZ07Otik2gs5kZ7qfM0mhdYH3hETGJn6zX6K', 'Colaborador 11', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('173f425e-cc0e-4c89-92e4-0f9b705651c6', 'colaborador12@atlas.local', 'v2:$2b$12$cwUODtGT.a1UZWIRHJXtieemNt2i3cqt05VuWWrg0Ux4nQFrSsleq', 'Colaborador 12', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('73b4a938-10b5-442d-ba3a-aa2f985c13fc', 'colaborador13@atlas.local', 'v2:$2b$12$euRAhPM66wV9su.x9fMMQ.6r2wQRFP4FCy1mt/zwYBVwVJkHbw2i6', 'Colaborador 13', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('d427f4b8-b960-4330-bb32-28e0e5a005a7', 'colaborador14@atlas.local', 'v2:$2b$12$CeGoi9dHZyg/w.8AixC7BeC4EaetWQVYiLBaDFe1VhuLVcO0g3SHq', 'Colaborador 14', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('e7985edf-53e5-4ec0-9223-963a706b0a36', 'colaborador15@atlas.local', 'v2:$2b$12$8D9rWjhc.L/QN56qdcNOqOZTfsy33QChILLDksloeo/awTVAJxlxG', 'Colaborador 15', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('208ca62a-5990-44a5-81af-849a6fde0833', 'colaborador16@atlas.local', 'v2:$2b$12$9kPm2UgS7i/9yh32lmDa9Oqkhxw0BRs0pgIsO8CNQgReUp4h3hrXm', 'Colaborador 16', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('08834837-f5cf-4325-a876-781a16a99c6d', 'colaborador17@atlas.local', 'v2:$2b$12$0.55fy3/CVjjjjesQgrfN.2cnE1Ocml3qVEqpD7vY1W9h0oLoGRoW', 'Colaborador 17', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('cc2d5e60-d817-453d-8a51-167e05f22ccc', 'colaborador18@atlas.local', 'v2:$2b$12$vEJQQLCpHps8qI/HJuj5jeiQsbh6HVxrkW2TOQleXiO8ULTLmma5C', 'Colaborador 18', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('c0855dff-e5d0-4891-9a60-1f3ca5595dab', 'colaborador19@atlas.local', 'v2:$2b$12$1Hbupy.rcCWLq/Ao48yIgueWY6EacDXD.8IuvPp3/F9MJT3k./iDK', 'Colaborador 19', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('5320ed45-0040-4aab-a898-c46b33d3f3b4', 'colaborador20@atlas.local', 'v2:$2b$12$uBOQEndFNgi9LdW1lT4eZ.wRn0nytjR/.xfpmQMgz8VtMpXTa7m2O', 'Colaborador 20', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('7a1c7dfe-517e-4709-83c8-b525c77467ed', 'colaborador21@atlas.local', 'v2:$2b$12$Tv/VHrUPmxT8tTon1EyipOY97b9/gIDCqCMxfvFftuxF6l9udAtYq', 'Colaborador 21', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('b480a54e-c14b-422c-9cff-78edb89bd75c', 'colaborador22@atlas.local', 'v2:$2b$12$.B4OBmKn.Yw54RjA5fB2reKlUL4uXN61ewNHBVwI1HA07B.jg6NJO', 'Colaborador 22', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('e1bd442f-bdce-4ba8-ab3d-af41f7e28865', 'colaborador23@atlas.local', 'v2:$2b$12$gctrqSjX/kmKmjfmS0IdwexjGki1LLqesLF4aIbgPm01rA6scE4We', 'Colaborador 23', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('2c10389b-737d-4ee4-bc04-58b714207baf', 'colaborador24@atlas.local', 'v2:$2b$12$c79IgA8sAVrnl/rhVpXMbuKVeVS/J2SaBk0aLr0uG9.Qv81/A/LGK', 'Colaborador 24', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('e273c07e-4653-4aa3-9219-52e609431b8b', 'colaborador25@atlas.local', 'v2:$2b$12$QwJMJWsKjRudWFI9WTmdVeNZw.0WZEbAWbUgWn6L5F1B6MFoA3GeK', 'Colaborador 25', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('0eb14bc9-bed8-4252-83fe-7c9e6f55b43e', 'colaborador26@atlas.local', 'v2:$2b$12$Kch8FTJQjyhhruELEmGoM.P8LArbPoRKG78l.8D3BWrwCUvwMqVPO', 'Colaborador 26', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('3fc0b8c4-3cb2-4c8c-a20a-f8d7e0241051', 'colaborador27@atlas.local', 'v2:$2b$12$dFEc5OrPzp5PF6jHvnZgae65rgbfUZtuBrhFAq1Btyf1CSiwUFm/W', 'Colaborador 27', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('82cb2d64-9cd9-40e6-a650-535efe8c50c6', 'colaborador28@atlas.local', 'v2:$2b$12$o6.9JDIXXXnCeql4dyMtm.rvSkV9g3H8HrbegAamipJidSmAPzVoy', 'Colaborador 28', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('8974b160-2f8c-430c-9889-d9e9b8230e32', 'colaborador29@atlas.local', 'v2:$2b$12$xtx2sFQDoP5vbObSUQmnPOuDD6RvOysCeR/u.EHaHl.KDrQfWKq3K', 'Colaborador 29', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('9d817728-7539-440b-b5f1-806a5679c905', 'colaborador30@atlas.local', 'v2:$2b$12$LQHnk67A3awgnjTWYNT4iuech1HUfLrHoIwZhA4sypaJNbYfWh8E6', 'Colaborador 30', 'user', '2026-11-07T00:28:44.515900+00:00'),
    ('98738f05-6c92-47e1-a35b-7cb7be2f80a5', 'admin1@atlas.local', 'v2:$2b$12$QwBkIKbFO46SR1vhRDzufe26IdW5JbZp0InN4VOXe4oL34mSH81LK', 'Admin 1', 'admin', '2026-12-09T14:51:52.438957+00:00')
) AS seed(id, email, password_hash, display_name, role, created_at)
WHERE NOT EXISTS (
    SELECT 1 FROM users WHERE lower(users.email) = lower(seed.email)
)
ON CONFLICT (email) DO NOTHING;
