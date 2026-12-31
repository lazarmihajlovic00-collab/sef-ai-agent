# Document search evaluation

Measured 2026-12-31 on 4 documents cut into 373 passages. The test questions and expected articles were written by the builder of the project, not by a tax adviser.

## Test set: search, 57 questions

| Search | Right article first | In top 3 | In top 6 | MRR@10 |
|---|---|---|---|---|
| keyword | 52.6% | 71.9% | 84.2% | 0.645 |
| vector | 82.5% | 93.0% | 96.5% | 0.883 |
| hybrid | 78.9% | 94.7% | 96.5% | 0.863 |

Answers with `gemini-3.5-flash-lite`. An answer counts as correct when the required facts are in it and a checked quote comes from the right article:

| Questions | Correct |
|---|---|
| Ordinary questions | 33 of 36 |
| Cyrillic, no diacritics, other word forms | 8 of 8 |
| Same question at two dates | 25 of 26 |
| Not in the documents (must say so) | 12 of 12 |

The date questions again, with and without the date handling:

| | Text rebuilt for the date | Newest text, date only in the question |
|---|---|---|
| Correct answers | 25 of 26 | 16 of 26 |
| Right at both dates | 12 of 13 | 3 of 13 |

| All questions | |
|---|---|
| Said "not in the documents" although it was | 3 |
| Answered, but a fact or the right source was missing or wrong | 1 |
| Quotes rejected by the word-for-word check | 0 |
| Cost per question at paid list price | $0.00165 |
| Median time | 2.6 s |

## Misses

- (test, 2026-12-31) Pogrešio sam u evidenciji PDV-a. Mogu li da izbegnem kaznu ako sam ispravim? Expected ['zef/član 18'], cited nothing: U dokumentima koje imam nema odgovora na ovo pitanje.
- (test, 2026-12-31) Ko nadzire primenu zakona o elektronskom fakturisanju? Expected ['zef/član 16'], cited nothing: U dokumentima koje imam nema odgovora na ovo pitanje.
- (test, 2026-12-31) Mogu li da odbijem prethodni porez po fakturi koju nisam prihvatio na SEF-u? Expected ['zpdv/član 28'], cited nothing: U dokumentima koje imam nema odgovora na ovo pitanje.
- (test, 2027-08-10) Kupujem voće od poljoprivrednika koji nije u PDV-u. Moram li tu nabavku da evidentiram u SEF-u? Expected ['zef/član 4b', 'zef/član 7 (izmene 80/2026)'], cited ['zef/član 4b']: Da, obaveznik poreza na dodatu vrednost kome je izvršen promet poljoprivrednih i šumskih proizvoda i poljoprivrednih usluga u Republici Srbiji od poljoprivrednika koji nije evidentiran za obavezu plaćanja PDV-a ima obavezu elektronskog evidentiranja te nabavke.

## Misses without the date handling

- (test, 2026-10-20) Poljoprivrednik se opredelio da plaća PDV. Koliko najmanje traje ta obaveza? Expected ['zpdv/član 34'], cited ['zpdv/član 34']: Obaveza plaćanja PDV za poljoprivrednika koji se opredelio za tu obavezu traje najmanje u tekućoj i narednoj kalendarskoj godini.
- (test, 2026-06-15) Kada poštanski operator ne mora da preuzme e-otpremnicu? Expected ['zeo/član 4'], cited ['zeo/član 4']: Poštanski operator nema obavezu preuzimanja elektronske otpremnice ukoliko je za prevoz poštanskih pošiljki, u skladu sa zakonom kojim se uređuju poštanske usluge, na adresnici naveden jedinstveni identifikacioni broj elektronske otpremnice poslate preko sistema elektronskih otpremnica.
- (test, 2027-08-10) Kupujem voće od poljoprivrednika koji nije u PDV-u. Moram li tu nabavku da evidentiram u SEF-u? Expected ['zef/član 4b', 'zef/član 7 (izmene 80/2026)'], cited ['zef/član 4b']: Da, imate obavezu elektronskog evidentiranja nabavke poljoprivrednih proizvoda od poljoprivrednika koji nije evidentiran za obavezu plaćanja PDV-a.
- (test, 2026-11-10) Da li uz PDV prijavu moram da predam i preliminarnu poresku prijavu? Expected ['zpdv/član 50a'], cited ['zpdv/član 50a']: Obveznik PDV podnosi poresku prijavu sa preliminarnom poreskom prijavom koja predstavlja prilog poreskoj prijavi. Ako obveznik PDV nije podneo poresku prijavu u roku propisanom zakonom, preliminarna poreska prijava dostavlja se poreskom organu na njegov zahtev.
- (test, 2026-11-05) U kom roku se podnosi zahtev za brisanje iz evidencije za PDV kad prometa više nema dovoljno? Expected ['zpdv/član 38a'], cited ['zpdv/član 38a']: Zahtev za brisanje iz evidencije za PDV podnosi se u roku od pet dana od dana prestanka obavljanja PDV aktivnosti.
- (test, 2026-07-20) Šaljem partnerima novine i časopise. Treba li mi e-otpremnica? Expected ['zeo/član 3'], cited ['zeo/član 3']: Ne, obaveza slanja elektronske otpremnice ne postoji za kretanje dobara koja su novine, časopisi i slično.
- (test, 2026-10-15) Prešao sam 8 miliona prometa i morao da uđem u PDV. Koliko najmanje ostajem? Expected ['zpdv/član 38'], cited ['zpdv/član 38']: Obaveza plaćanja PDV traje najmanje u tekućoj i narednoj kalendarskoj godini.
- (test, 2026-12-05) Zakasnio sam sa prijavom u PDV. Mogu li u prvoj poreskoj prijavi da ispravim PDV za ranije periode? Expected ['zpdv/član 50'], cited ['zpdv/član 50']: Obveznik PDV iz člana 38. stav 1. ovog zakona, koji se nije evidentirao za obavezu plaćanja PDV u propisanom roku, ima pravo da u prvoj poreskoj prijavi, koju podnosi posle evidentiranja za obavezu plaćanja PDV, izvrši korekciju PDV za prethodne poreske periode.
- (test, 2027-03-20) Mogu li u SEF-u da vidim spisak izvoznih carinskih deklaracija? Expected ['zef/član 4v', 'zef/član 7 (izmene 80/2026)'], cited nothing: U dokumentima koje imam nema odgovora na ovo pitanje.
- (test, 2026-11-20) Odobren mi je mesečni poreski period. Kada mogu da tražim povratak na tromesečni? Expected ['zpdv/član 48'], cited ['zpdv/član 48']: Zahtev za prestanak odobrenog poreskog perioda podnosi se počev od 20. decembra zaključno sa 31. decembrom tekuće godine.
