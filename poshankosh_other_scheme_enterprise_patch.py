#!/usr/bin/env python3
"""
PoshanKosh Other Scheme Receipts & Utilization — End-to-End Enterprise Patcher
=============================================================================
Idempotent, source-compatible repo-root patcher for ZIP-based CI builds.
Applies cleanly after poshankosh_voice_memory_enterprise_patch.py and before
Gradle bootstrap / Drift codegen.

What it updates / adds:
1. lib/features/registers/scheme_register.dart
   - Approved 3-screen PoshanKosh White & Green UI (Light + Dark mode, Hindi/English I18n)
   - Screen 1: Other Schemes (FY selector, combined FY balance, per-scheme cards, Add receipt with similar-name suggestion)
   - Screen 2: Selected Scheme (Opening, FY Receipts, FY Expenditure, Closing, multi-receipt list with Receipt #ID/date/UTR/FY balance, Add receipt to scheme)
   - Screen 3: Selected Receipt & Expenses (Balance left, chronological running-balance history, tap-to-view Expense details sheet with Balance after expense, Add expense with selected receipt header & distinct Expense date, Principal plan, Report preview/share)
2. lib/core/assistant/other_scheme_ai_engine.dart
   - Shared Voice + Typed NLU engine (Hindi / Hinglish / English)
   - Supports READ, ADD RECEIPT, ADD EXPENSE, UPDATE/REPLACE, DELETE/REVERSE, REPORT, and Pause/Resume/Dismiss ("Kahan the hum?", "Ho gaya")
   - Uses RegisterStore.addFund / useFund / reversePayment / planFund / funds / fundUses (single cashbook transaction, integer paise, exact fund_id linking, single-flight lock, PrincipalSession.paid & school scope checks)
3. lib/features/assistant/poshankosh_voice_assistant.dart
   - Wires OtherSchemeAiEngine into _handleInput (shared by both final STT transcript and typed input)
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

MARKER = "// PK_OTHER_SCHEME_ENTERPRISE_V1"

SCHEME_REGISTER_DART = r'''// PK_OTHER_SCHEME_ENTERPRISE_V1
import 'package:flutter/material.dart';
import '../../core/data/local_store.dart';
import '../../core/data/register_events.dart';
import '../../core/data/register_store.dart';
import '../../core/i18n/app_language.dart';
import '../../core/theme/app_theme.dart';
import '../../domain/register_accounting.dart';
import '../banking/correction_dialogs.dart';
import 'register_forms.dart';
import 'sheets/register_sheet_screen.dart';
import 'sheets/sheet_data.dart';
import 'sheets/sheet_export.dart';

String _osFormatDate(String iso) {
  if (iso.length < 10) return iso;
  const months = [
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
  ];
  final m = int.tryParse(iso.substring(5, 7)) ?? 1;
  final d = iso.substring(8, 10);
  final y = iso.substring(0, 4);
  return '$d ${months[(m - 1).clamp(0, 11)]} $y';
}

Widget _osBalanceHero({
  required BuildContext context,
  required String title,
  required String amountText,
  String? subtitle,
  List<(String, String)> stats = const [],
}) {
  return Container(
    width: double.infinity,
    padding: const EdgeInsets.all(18),
    decoration: BoxDecoration(
      color: PK.green,
      borderRadius: BorderRadius.circular(18),
      boxShadow: [
        BoxShadow(
          color: PK.green.withValues(alpha: 0.18),
          blurRadius: 12,
          offset: const Offset(0, 4),
        ),
      ],
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        PKText(
          title,
          style: const TextStyle(
            color: Colors.white70,
            fontSize: 13,
            fontWeight: FontWeight.w600,
          ),
        ),
        const SizedBox(height: 4),
        Text(
          amountText,
          style: const TextStyle(
            color: Colors.white,
            fontSize: 32,
            fontWeight: FontWeight.w800,
            letterSpacing: -0.5,
          ),
        ),
        if (subtitle != null && subtitle.isNotEmpty) ...[
          const SizedBox(height: 4),
          PKText(
            subtitle,
            style: const TextStyle(color: Colors.white70, fontSize: 12),
          ),
        ],
        if (stats.isNotEmpty) ...[
          const SizedBox(height: 12),
          Container(height: 1, color: Colors.white24),
          const SizedBox(height: 12),
          Row(
            children: [
              for (var i = 0; i < stats.length; i++) ...[
                if (i > 0)
                  Container(
                    width: 1,
                    height: 30,
                    margin: const EdgeInsets.symmetric(horizontal: 12),
                    color: Colors.white24,
                  ),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      PKText(
                        stats[i].$1,
                        style: const TextStyle(
                          color: Colors.white70,
                          fontSize: 11,
                        ),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        stats[i].$2,
                        style: const TextStyle(
                          color: Colors.white,
                          fontSize: 16,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ],
          ),
        ],
      ],
    ),
  );
}

List<String> _osSuggestSimilarSchemes(String query, Iterable<String> existing) {
  final q = query.trim().toLowerCase();
  if (q.length < 2) return const [];
  final qTokens = q.split(RegExp(r'\s+')).where((t) => t.length >= 2).toSet();
  final matches = <String>[];
  for (final name in existing) {
    final nl = name.toLowerCase();
    if (nl == q) continue;
    if (nl.contains(q) || q.contains(nl)) {
      matches.add(name);
      continue;
    }
    final nTokens = nl.split(RegExp(r'\s+')).where((t) => t.length >= 2).toSet();
    if (qTokens.intersection(nTokens).isNotEmpty) {
      matches.add(name);
    }
  }
  return matches.take(3).toList();
}

Future<bool> _showOsAddReceiptDialog({
  required BuildContext context,
  required RegisterStore store,
  required List<String> existingSchemes,
  String? preselectedScheme,
}) async {
  final schemeCtrl = TextEditingController(text: preselectedScheme ?? '');
  final amountCtrl = TextEditingController();
  final refCtrl = TextEditingController();
  final noteCtrl = TextEditingController();
  var date = LocalStore.instance.today;
  var source = 'government';
  var busy = false;
  var saved = false;
  final lockedScheme = preselectedScheme != null && preselectedScheme.trim().isNotEmpty;

  await showDialog<void>(
    context: context,
    builder: (ctx) => StatefulBuilder(
      builder: (ctx, update) {
        final suggestions = lockedScheme
            ? const <String>[]
            : _osSuggestSimilarSchemes(schemeCtrl.text, existingSchemes);
        return AlertDialog(
          title: PKText(lockedScheme ? 'Add receipt to scheme' : 'Add receipt'),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (lockedScheme)
                  Container(
                    margin: const EdgeInsets.only(bottom: 12),
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(
                      color: PK.softGreen,
                      borderRadius: BorderRadius.circular(10),
                    ),
                    child: Text(
                      preselectedScheme,
                      style: const TextStyle(
                        color: PK.green,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  )
                else ...[
                  if (existingSchemes.isNotEmpty) ...[
                    Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: Wrap(
                        spacing: 6,
                        runSpacing: 6,
                        children: [
                          for (final s in existingSchemes)
                            ChoiceChip(
                              label: Text(s, style: const TextStyle(fontSize: 12)),
                              selected: schemeCtrl.text.trim() == s,
                              onSelected: busy
                                  ? null
                                  : (_) => update(() => schemeCtrl.text = s),
                            ),
                        ],
                      ),
                    ),
                  ],
                  TextField(
                    controller: schemeCtrl,
                    enabled: !busy,
                    onChanged: (_) => update(() {}),
                    decoration: InputDecoration(
                      labelText: I18n.tr(ctx, 'Scheme / work name / योजना का नाम'),
                    ),
                  ),
                  if (suggestions.isNotEmpty)
                    Container(
                      margin: const EdgeInsets.only(top: 6),
                      padding: const EdgeInsets.all(8),
                      decoration: BoxDecoration(
                        color: PK.softAmber,
                        borderRadius: BorderRadius.circular(10),
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          const PKText(
                            'मिलती-जुलती मौजूदा योजना (चुनने के लिए टैप करें):',
                            style: TextStyle(fontSize: 11, fontWeight: FontWeight.w600),
                          ),
                          const SizedBox(height: 4),
                          Wrap(
                            spacing: 6,
                            children: [
                              for (final sug in suggestions)
                                ActionChip(
                                  label: Text(sug, style: const TextStyle(fontSize: 12)),
                                  onPressed: busy
                                      ? null
                                      : () => update(() => schemeCtrl.text = sug),
                                ),
                            ],
                          ),
                        ],
                      ),
                    ),
                  const SizedBox(height: 12),
                ],
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  title: PKText('Receipt date: ${_osFormatDate(date)}'),
                  trailing: const Icon(Icons.calendar_month),
                  onTap: busy
                      ? null
                      : () async {
                          final d = await selectRegisterDate(ctx, date);
                          if (d != null && ctx.mounted) update(() => date = d);
                        },
                ),
                registerInput(
                  amountCtrl,
                  'Received ₹ / प्राप्त राशि',
                  number: true,
                ),
                registerInput(refCtrl, 'Bank reference / UTR (optional)'),
                DropdownButtonFormField<String>(
                  initialValue: source,
                  decoration: InputDecoration(
                    labelText: I18n.tr(ctx, 'Source / स्रोत'),
                  ),
                  items: const [
                    DropdownMenuItem(value: 'government', child: PKText('Government / सरकारी')),
                    DropdownMenuItem(value: 'external', child: PKText('External / अन्य')),
                    DropdownMenuItem(value: 'personal', child: PKText('Personal / निजी')),
                  ],
                  onChanged: busy
                      ? null
                      : (v) {
                          if (v != null) update(() => source = v);
                        },
                ),
                const SizedBox(height: 10),
                if (source == 'personal')
                  registerInput(noteCtrl, 'Reason for personal deposit (4+ chars)'),
                const PKText(
                  'यह नई manual BANK receipt है। Statement में entry पहले मौजूद हो तो उसी को classify करें; दोबारा receipt न बनाएँ। Exempt groups इस अन्य-योजना register में नहीं दिखेंगे।',
                  style: TextStyle(fontSize: 11),
                ),
              ],
            ),
          ),
          actions: [
            TextButton(
              onPressed: busy ? null : () => Navigator.pop(ctx),
              child: const PKText('Cancel'),
            ),
            FilledButton(
              onPressed: busy
                  ? null
                  : () async {
                      if (busy) return;
                      update(() => busy = true);
                      try {
                        final amtPaise = decimalUnits(amountCtrl.text, 2);
                        if (amtPaise <= 0) {
                          throw ArgumentError('Enter positive amount / धनात्मक राशि दर्ज करें');
                        }
                        await store.addFund(
                          date: date,
                          scheme: schemeCtrl.text.trim(),
                          category: 'other',
                          amount: amtPaise,
                          source: source,
                          note: noteCtrl.text.trim(),
                          reference: refCtrl.text.trim(),
                        );
                        saved = true;
                        RegisterEvents.notify();
                        if (ctx.mounted) Navigator.pop(ctx);
                      } catch (e) {
                        if (ctx.mounted) registerError(ctx, e);
                      } finally {
                        if (ctx.mounted) update(() => busy = false);
                      }
                    },
              child: const PKText('Save'),
            ),
          ],
        );
      },
    ),
  );

  for (final c in [schemeCtrl, amountCtrl, refCtrl, noteCtrl]) {
    c.dispose();
  }
  return saved;
}

class SchemeRegisterScreen extends StatefulWidget {
  const SchemeRegisterScreen({super.key});
  @override
  State<SchemeRegisterScreen> createState() => _SchemeState();
}

class _SchemeState extends State<SchemeRegisterScreen> {
  final store = RegisterStore.instance;
  late String selectedFy = RegisterStore.fiscalYear(LocalStore.instance.today);
  List<Map<String, dynamic>> rows = [];
  String? error;
  bool loading = true;

  List<String> get _fyChoices {
    final curStart = int.parse(
      RegisterStore.fiscalYear(LocalStore.instance.today).substring(0, 4),
    );
    return [
      for (var y = curStart + 1; y >= curStart - 4; y--)
        '$y-${(y + 1).toString().substring(2)}',
    ];
  }

  @override
  void initState() {
    super.initState();
    load();
  }

  Future<void> load() async {
    if (mounted) setState(() => loading = true);
    try {
      final data = await store.funds(selectedFy);
      if (mounted) {
        setState(() {
          rows = data;
          error = null;
          loading = false;
        });
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          error = '$e';
          loading = false;
        });
      }
    }
  }

  Future<void> _openReport({required bool exportPdf}) async {
    final month = '${selectedFy.substring(0, 4)}-04';
    if (!exportPdf) {
      await Navigator.push(
        context,
        MaterialPageRoute(
          builder: (_) => RegisterSheetScreen(
            kind: 'scheme',
            title: 'अन्य योजना पंजी / Other Schemes',
            month: month,
          ),
        ),
      );
      return;
    }
    try {
      final data = SheetData.schemes(month, rows);
      await SheetExport.save(data, month, pdf: true);
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: PKText('PDF रिपोर्ट तैयार हो गई')),
        );
      }
    } catch (e) {
      if (mounted) registerError(context, e);
    }
  }

  @override
  Widget build(BuildContext context) {
    final schemeNames = <String>[];
    for (final r in rows) {
      final n = '${r['scheme_name']}';
      if (!schemeNames.contains(n)) schemeNames.add(n);
    }
    final totalAvailable = rows.fold<int>(
      0,
      (s, r) => s + (r['amount_paise'] as int) - (r['spent_paise'] as int),
    );
    final isDark = Theme.of(context).brightness == Brightness.dark;

    return Scaffold(
      backgroundColor: isDark ? null : Colors.white,
      appBar: AppBar(
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              'PoshanKosh',
              style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: PK.green),
            ),
            PKText(
              'Other Schemes',
              style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w800),
            ),
          ],
        ),
        actions: [
          IconButton(
            tooltip: 'Report Preview',
            icon: const Icon(Icons.table_chart_outlined),
            onPressed: () => _openReport(exportPdf: false),
          ),
          IconButton(
            tooltip: 'Export PDF',
            icon: const Icon(Icons.picture_as_pdf_outlined),
            onPressed: () => _openReport(exportPdf: true),
          ),
          IconButton(
            tooltip: 'Refresh',
            icon: const Icon(Icons.refresh),
            onPressed: load,
          ),
        ],
      ),
      body: Column(
        children: [
          Expanded(
            child: ListView(
              padding: const EdgeInsets.fromLTRB(16, 10, 16, 20),
              children: [
                Row(
                  children: [
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 12),
                      decoration: BoxDecoration(
                        border: Border.all(color: Colors.grey.shade300),
                        borderRadius: BorderRadius.circular(12),
                      ),
                      child: DropdownButtonHideUnderline(
                        child: DropdownButton<String>(
                          value: selectedFy,
                          items: [
                            for (final fy in _fyChoices)
                              DropdownMenuItem(
                                value: fy,
                                child: Text('FY $fy', style: const TextStyle(fontWeight: FontWeight.w600)),
                              ),
                          ],
                          onChanged: (v) {
                            if (v != null) {
                              setState(() => selectedFy = v);
                              load();
                            }
                          },
                        ),
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: PKText(
                        'FY $selectedFy • Combined closing balance',
                        style: Theme.of(context).textTheme.bodySmall,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                _osBalanceHero(
                  context: context,
                  title: 'Available balance',
                  amountText: '₹${money(totalAvailable)}',
                  subtitle: 'FY $selectedFy • ${schemeNames.length} scheme(s)',
                ),
                const SizedBox(height: 10),
                PKText(
                  'MDM/cooking cost, egg/fruit, ragi और bank interest इस पंजी और 7-day reminder से बाहर हैं।',
                  style: Theme.of(context).textTheme.bodySmall,
                ),
                if (error != null) ...[
                  const SizedBox(height: 8),
                  PKText(
                    error!,
                    style: TextStyle(color: Theme.of(context).colorScheme.error),
                  ),
                ],
                const SizedBox(height: 14),
                const PKText(
                  'Schemes',
                  style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
                ),
                const SizedBox(height: 8),
                if (loading)
                  const Padding(
                    padding: EdgeInsets.all(24),
                    child: Center(child: CircularProgressIndicator()),
                  )
                else if (schemeNames.isEmpty)
                  Card(
                    child: Padding(
                      padding: const EdgeInsets.all(18),
                      child: PKText(
                        'इस FY ($selectedFy) में अभी कोई अन्य योजना राशि नहीं है। नीचे "Add receipt" से जोड़ें।',
                      ),
                    ),
                  )
                else
                  for (final name in schemeNames)
                    Builder(
                      builder: (context) {
                        final sRows = rows.where((r) => r['scheme_name'] == name).toList();
                        final received = sRows.fold<int>(
                          0,
                          (s, r) => s + (r['opening_paise'] as int) + (r['received_in_fy'] as int),
                        );
                        final spent = sRows.fold<int>(
                          0,
                          (s, r) => s + (r['spent_in_fy'] as int),
                        );
                        final closing = sRows.fold<int>(
                          0,
                          (s, r) => s + (r['amount_paise'] as int) - (r['spent_paise'] as int),
                        );
                        return Padding(
                          padding: const EdgeInsets.only(bottom: 10),
                          child: Card(
                            child: ListTile(
                              contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
                              title: Text(
                                name,
                                style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 15),
                              ),
                              subtitle: Padding(
                                padding: const EdgeInsets.only(top: 4),
                                child: Text(
                                  'Received ₹${money(received)} • Spent ₹${money(spent)}',
                                  style: Theme.of(context).textTheme.bodySmall,
                                ),
                              ),
                              trailing: Row(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  Text(
                                    '₹${money(closing)}',
                                    style: const TextStyle(
                                      fontWeight: FontWeight.w800,
                                      fontSize: 16,
                                      color: PK.green,
                                    ),
                                  ),
                                  const SizedBox(width: 4),
                                  const Icon(Icons.chevron_right),
                                ],
                              ),
                              onTap: () async {
                                await Navigator.push(
                                  context,
                                  MaterialPageRoute(
                                    builder: (_) => SchemeDetailScreen(
                                      schemeName: name,
                                      fy: selectedFy,
                                    ),
                                  ),
                                );
                                await load();
                              },
                            ),
                          ),
                        );
                      },
                    ),
              ],
            ),
          ),
          SafeArea(
            top: false,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 14),
              child: SizedBox(
                width: double.infinity,
                child: FilledButton(
                  onPressed: () async {
                    final ok = await _showOsAddReceiptDialog(
                      context: context,
                      store: store,
                      existingSchemes: schemeNames,
                    );
                    if (ok) await load();
                  },
                  child: const PKText('Add receipt'),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class SchemeDetailScreen extends StatefulWidget {
  final String schemeName;
  final String fy;
  const SchemeDetailScreen({
    super.key,
    required this.schemeName,
    required this.fy,
  });
  @override
  State<SchemeDetailScreen> createState() => _SchemeDetailState();
}

class _SchemeDetailState extends State<SchemeDetailScreen> {
  final store = RegisterStore.instance;
  List<Map<String, dynamic>> receipts = [];
  String? error;
  bool loading = true;

  @override
  void initState() {
    super.initState();
    load();
  }

  Future<void> load() async {
    if (mounted) setState(() => loading = true);
    try {
      final all = await store.funds(widget.fy);
      final filtered = all.where((r) => r['scheme_name'] == widget.schemeName).toList();
      filtered.sort((a, b) {
        final dCmp = '${b['receipt_date']}'.compareTo('${a['receipt_date']}');
        if (dCmp != 0) return dCmp;
        return (b['id'] as int).compareTo(a['id'] as int);
      });
      if (mounted) {
        setState(() {
          receipts = filtered;
          error = null;
          loading = false;
        });
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          error = '$e';
          loading = false;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final opening = receipts.fold<int>(0, (s, r) => s + (r['opening_paise'] as int));
    final receivedInFy = receipts.fold<int>(0, (s, r) => s + (r['received_in_fy'] as int));
    final spentInFy = receipts.fold<int>(0, (s, r) => s + (r['spent_in_fy'] as int));
    final closing = receipts.fold<int>(
      0,
      (s, r) => s + (r['amount_paise'] as int) - (r['spent_paise'] as int),
    );
    final isDark = Theme.of(context).brightness == Brightness.dark;

    return Scaffold(
      backgroundColor: isDark ? null : Colors.white,
      appBar: AppBar(
        title: Text(widget.schemeName, style: const TextStyle(fontWeight: FontWeight.w800)),
        actions: [
          IconButton(icon: const Icon(Icons.refresh), onPressed: load),
        ],
      ),
      body: Column(
        children: [
          Expanded(
            child: ListView(
              padding: const EdgeInsets.fromLTRB(16, 10, 16, 20),
              children: [
                _osBalanceHero(
                  context: context,
                  title: 'Available balance',
                  amountText: '₹${money(closing)}',
                  subtitle: 'FY ${widget.fy} Closing Balance',
                  stats: [
                    if (opening > 0) ('Opening', '₹${money(opening)}'),
                    ('Received', '₹${money(receivedInFy)}'),
                    ('Spent', '₹${money(spentInFy)}'),
                  ],
                ),
                if (error != null) ...[
                  const SizedBox(height: 8),
                  PKText(error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
                ],
                const SizedBox(height: 16),
                const PKText(
                  'Receipts',
                  style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
                ),
                const SizedBox(height: 8),
                if (loading)
                  const Padding(
                    padding: EdgeInsets.all(24),
                    child: Center(child: CircularProgressIndicator()),
                  )
                else if (receipts.isEmpty)
                  const Card(
                    child: Padding(
                      padding: EdgeInsets.all(16),
                      child: PKText('इस FY में कोई प्राप्ति नहीं मिली।'),
                    ),
                  )
                else
                  for (final fund in receipts)
                    Builder(
                      builder: (context) {
                        final recAmt = fund['amount_paise'] as int;
                        final fyBal = recAmt - (fund['spent_paise'] as int);
                        final refStr = '${fund['reference'] ?? ''}'.trim();
                        final carried = fund['carried_forward'] == true;
                        return Padding(
                          padding: const EdgeInsets.only(bottom: 10),
                          child: Card(
                            child: ListTile(
                              contentPadding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
                              title: Text(
                                'Receipt #${fund['id']}',
                                style: const TextStyle(fontWeight: FontWeight.w700),
                              ),
                              subtitle: Text(
                                '${_osFormatDate('${fund['receipt_date']}')}'
                                '${refStr.isNotEmpty ? ' • UTR: $refStr' : ''}'
                                '${carried ? ' • पिछला FY' : ''}',
                                style: Theme.of(context).textTheme.bodySmall,
                              ),
                              trailing: Row(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  Column(
                                    mainAxisAlignment: MainAxisAlignment.center,
                                    crossAxisAlignment: CrossAxisAlignment.end,
                                    children: [
                                      Text(
                                        '₹${money(recAmt)}',
                                        style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 15),
                                      ),
                                      Text(
                                        'FY balance ₹${money(fyBal)}',
                                        style: const TextStyle(fontSize: 11, color: PK.green, fontWeight: FontWeight.w600),
                                      ),
                                    ],
                                  ),
                                  const SizedBox(width: 4),
                                  const Icon(Icons.chevron_right),
                                ],
                              ),
                              onTap: () async {
                                await Navigator.push(
                                  context,
                                  MaterialPageRoute(
                                    builder: (_) => FundDetailScreen(fund: fund),
                                  ),
                                );
                                await load();
                              },
                            ),
                          ),
                        );
                      },
                    ),
              ],
            ),
          ),
          SafeArea(
            top: false,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 14),
              child: SizedBox(
                width: double.infinity,
                child: OutlinedButton(
                  style: OutlinedButton.styleFrom(
                    side: const BorderSide(color: PK.green, width: 1.5),
                    foregroundColor: PK.green,
                    padding: const EdgeInsets.symmetric(vertical: 15),
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                  ),
                  onPressed: () async {
                    final ok = await _showOsAddReceiptDialog(
                      context: context,
                      store: store,
                      existingSchemes: [widget.schemeName],
                      preselectedScheme: widget.schemeName,
                    );
                    if (ok) await load();
                  },
                  child: const PKText(
                    'Add receipt to scheme',
                    style: TextStyle(fontWeight: FontWeight.w700),
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class FundDetailScreen extends StatefulWidget {
  final Map<String, dynamic> fund;
  const FundDetailScreen({super.key, required this.fund});
  @override
  State<FundDetailScreen> createState() => _FundState();
}

class _FundState extends State<FundDetailScreen> {
  final store = RegisterStore.instance;
  List<Map<String, dynamic>> uses = [];
  String? error;
  bool loading = true;

  @override
  void initState() {
    super.initState();
    load();
  }

  Future<void> load() async {
    if (mounted) setState(() => loading = true);
    try {
      final data = await store.fundUses(widget.fund['id'] as int);
      data.sort((a, b) {
        final dCmp = '${a['entry_date']}'.compareTo('${b['entry_date']}');
        if (dCmp != 0) return dCmp;
        return (a['id'] as int).compareTo(b['id'] as int);
      });
      if (mounted) {
        setState(() {
          uses = data;
          error = null;
          loading = false;
        });
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          error = '$e';
          loading = false;
        });
      }
    }
  }

  Future<void> spend() async {
    final amountCtrl = TextEditingController(),
        descCtrl = TextEditingController(),
        refCtrl = TextEditingController();
    var date = LocalStore.instance.today;
    final recDate = '${widget.fund['receipt_date']}';
    if (date.compareTo(recDate) < 0) date = recDate;
    var busy = false;

    final currentSpent = uses.fold<int>(0, (s, r) => s + (r['amount_paise'] as int));
    final currentAvail = (widget.fund['amount_paise'] as int) - currentSpent;

    await showDialog<void>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, update) => AlertDialog(
          title: const PKText('Add expense'),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Container(
                  padding: const EdgeInsets.all(10),
                  margin: const EdgeInsets.only(bottom: 12),
                  decoration: BoxDecoration(
                    color: PK.softGreen,
                    borderRadius: BorderRadius.circular(12),
                  ),
                  child: Row(
                    children: [
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const PKText(
                              'Selected receipt',
                              style: TextStyle(fontSize: 11, fontWeight: FontWeight.w700, color: PK.green),
                            ),
                            Text(
                              '${widget.fund['scheme_name']}',
                              style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13),
                            ),
                            Text(
                              'Receipt #${widget.fund['id']} • ${_osFormatDate(recDate)}',
                              style: const TextStyle(fontSize: 11),
                            ),
                          ],
                        ),
                      ),
                      Column(
                        crossAxisAlignment: CrossAxisAlignment.end,
                        children: [
                          const PKText('Available', style: TextStyle(fontSize: 11)),
                          Text(
                            '₹${money(currentAvail)}',
                            style: const TextStyle(
                              fontWeight: FontWeight.w800,
                              fontSize: 15,
                              color: PK.green,
                            ),
                          ),
                        ],
                      ),
                    ],
                  ),
                ),
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  title: PKText('Expense date: ${_osFormatDate(date)}'),
                  trailing: const Icon(Icons.calendar_month),
                  onTap: busy
                      ? null
                      : () async {
                          final d = await selectRegisterDate(ctx, date);
                          if (d != null && ctx.mounted) update(() => date = d);
                        },
                ),
                registerInput(amountCtrl, 'Amount ₹', number: true),
                registerInput(descCtrl, 'Expense details / किस काम पर खर्च'),
                registerInput(refCtrl, 'Voucher / reference (optional)'),
                const PKText(
                  'यह actual CASH payment cashbook में एक बार जुड़ेगा।',
                  style: TextStyle(fontSize: 11),
                ),
              ],
            ),
          ),
          actions: [
            TextButton(
              onPressed: busy ? null : () => Navigator.pop(ctx),
              child: const PKText('Cancel'),
            ),
            FilledButton(
              onPressed: busy
                  ? null
                  : () async {
                      if (busy) return;
                      update(() => busy = true);
                      try {
                        final amtPaise = decimalUnits(amountCtrl.text, 2);
                        if (amtPaise <= 0) {
                          throw ArgumentError('Enter positive amount / धनात्मक राशि दर्ज करें');
                        }
                        if (date.compareTo(recDate) < 0) {
                          throw StateError('Expense date cannot precede receipt date ($recDate)');
                        }
                        await store.useFund(
                          widget.fund['id'] as int,
                          date: date,
                          amount: amtPaise,
                          description: descCtrl.text.trim(),
                          reference: refCtrl.text.trim(),
                        );
                        RegisterEvents.notify();
                        if (ctx.mounted) Navigator.pop(ctx);
                        await load();
                      } catch (e) {
                        if (ctx.mounted) registerError(ctx, e);
                      } finally {
                        if (ctx.mounted) update(() => busy = false);
                      }
                    },
              child: const PKText('Save payment'),
            ),
          ],
        ),
      ),
    );
    amountCtrl.dispose();
    descCtrl.dispose();
    refCtrl.dispose();
  }

  Future<void> plan() async {
    final note = TextEditingController(
      text: widget.fund['plan_note'] as String? ?? '',
    );
    String? review = widget.fund['review_date'] as String?;
    var busy = false;
    await showDialog<void>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, update) => AlertDialog(
          title: const PKText('Principal plan / उपयोग का कार्यक्रम'),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                registerInput(note, 'Meetings / period / instructions / योजना'),
                const PKText(
                  'App quarterly/half-yearly/annual schedule नहीं मानेगी। आप अगली समीक्षा तय करें। यह सरकारी खर्च की deadline नहीं है।',
                  style: TextStyle(fontSize: 12),
                ),
                ListTile(
                  title: PKText(
                    'Review reminder / समीक्षा: ${review == null ? 'No deferral' : displayDay(review!)}',
                  ),
                  onTap: busy
                      ? null
                      : () async {
                          final now = DateTime.now();
                          final selected = await showDatePicker(
                            context: ctx,
                            initialDate: now,
                            firstDate: now,
                            lastDate: DateTime(2100),
                          );
                          if (selected != null && ctx.mounted) {
                            update(() => review = isoDay(selected));
                          }
                        },
                ),
                TextButton(
                  onPressed: busy ? null : () => update(() => review = null),
                  child: const PKText('Remove deferral / सामान्य reminder'),
                ),
              ],
            ),
          ),
          actions: [
            TextButton(
              onPressed: busy ? null : () => Navigator.pop(ctx),
              child: const PKText('Cancel'),
            ),
            FilledButton(
              onPressed: busy
                  ? null
                  : () async {
                      update(() => busy = true);
                      try {
                        await store.planFund(
                          widget.fund['id'] as int,
                          note: note.text,
                          reviewDate: review,
                        );
                        widget.fund['plan_note'] = note.text;
                        widget.fund['review_date'] = review;
                        if (ctx.mounted) Navigator.pop(ctx);
                        if (mounted) setState(() {});
                      } catch (e) {
                        if (ctx.mounted) registerError(ctx, e);
                      } finally {
                        if (ctx.mounted) update(() => busy = false);
                      }
                    },
              child: const PKText('Save plan'),
            ),
          ],
        ),
      ),
    );
    note.dispose();
  }

  void _showExpenseSheet(Map<String, dynamic> row, int balanceAfterPaise) {
    final voucher = '${row['reference'] ?? ''}'.trim();
    showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      builder: (ctx) => Padding(
        padding: const EdgeInsets.fromLTRB(20, 4, 20, 24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const PKText(
              'Expense details',
              style: TextStyle(fontSize: 18, fontWeight: FontWeight.w800, color: PK.green),
            ),
            const SizedBox(height: 6),
            Text(
              '${row['description']}',
              style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 12),
            const Divider(height: 1),
            _detailRow('Date', _osFormatDate('${row['entry_date']}')),
            _detailRow('Amount', '₹${money(row['amount_paise'] as int)}'),
            _detailRow('Balance after expense', '₹${money(balanceAfterPaise)}'),
            _detailRow('Voucher', voucher.isEmpty ? '-' : voucher),
            const SizedBox(height: 14),
            Row(
              children: [
                Expanded(
                  child: OutlinedButton(
                    onPressed: () async {
                      Navigator.pop(ctx);
                      await paymentCorrection(context, {
                        'cashbook_id': row['ledger_id'],
                        'kind': 'scheme_expense',
                        'entry_date': row['entry_date'],
                        'amount_paise': row['amount_paise'],
                        'description': row['description'],
                      });
                      await load();
                    },
                    child: const PKText('Correct / Reverse'),
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _detailRow(String label, String val) {
    return Container(
      padding: const EdgeInsets.symmetric(vertical: 10),
      decoration: BoxDecoration(
        border: Border(bottom: BorderSide(color: Colors.grey.shade200)),
      ),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceBetween,
        children: [
          PKText(label, style: const TextStyle(fontWeight: FontWeight.w600)),
          Text(val, style: const TextStyle(fontWeight: FontWeight.w700)),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final received = widget.fund['amount_paise'] as int;
    final spent = uses.fold<int>(0, (sum, r) => sum + (r['amount_paise'] as int));
    final available = received - spent;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final recDate = '${widget.fund['receipt_date']}';

    // Calculate chronological running balance after each expense
    var running = received;
    final runningBalances = <int>[];
    for (final u in uses) {
      running -= (u['amount_paise'] as int);
      runningBalances.add(running);
    }

    return Scaffold(
      backgroundColor: isDark ? null : Colors.white,
      appBar: AppBar(
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'Receipt #${widget.fund['id']}',
              style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 18),
            ),
            Text(
              '${widget.fund['scheme_name']} • ${_osFormatDate(recDate)}',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          ],
        ),
        actions: [
          IconButton(
            tooltip: 'Principal plan',
            icon: const Icon(Icons.event_note_outlined),
            onPressed: plan,
          ),
          IconButton(icon: const Icon(Icons.refresh), onPressed: load),
        ],
      ),
      body: Column(
        children: [
          Expanded(
            child: ListView(
              padding: const EdgeInsets.fromLTRB(16, 10, 16, 20),
              children: [
                _osBalanceHero(
                  context: context,
                  title: 'Balance left',
                  amountText: '₹${money(available)}',
                  subtitle: 'Spendable balance for Receipt #${widget.fund['id']}',
                  stats: [
                    ('Received', '₹${money(received)}'),
                    ('Spent', '₹${money(spent)}'),
                  ],
                ),
                if ('${widget.fund['plan_note'] ?? ''}'.trim().isNotEmpty) ...[
                  const SizedBox(height: 10),
                  Card(
                    child: ListTile(
                      dense: true,
                      leading: const Icon(Icons.assignment_outlined, color: PK.green),
                      title: PKText('Principal plan: ${widget.fund['plan_note']}'),
                      onTap: plan,
                    ),
                  ),
                ],
                if (error != null) ...[
                  const SizedBox(height: 8),
                  PKText(error!, style: TextStyle(color: Theme.of(context).colorScheme.error)),
                ],
                const SizedBox(height: 16),
                const PKText(
                  'Expense details',
                  style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
                ),
                const SizedBox(height: 8),
                if (loading)
                  const Padding(
                    padding: EdgeInsets.all(24),
                    child: Center(child: CircularProgressIndicator()),
                  )
                else if (uses.isEmpty)
                  const Card(
                    child: Padding(
                      padding: EdgeInsets.all(16),
                      child: PKText('अभी इस प्राप्ति से कोई खर्च दर्ज नहीं हुआ है।'),
                    ),
                  )
                else
                  for (var i = 0; i < uses.length; i++)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 8),
                      child: Card(
                        child: ListTile(
                          title: Text(
                            '${uses[i]['description']}',
                            style: const TextStyle(fontWeight: FontWeight.w700),
                          ),
                          subtitle: Text(
                            '${_osFormatDate('${uses[i]['entry_date']}')}'
                            '${'${uses[i]['reference'] ?? ''}'.trim().isNotEmpty ? ' • Voucher: ${uses[i]['reference']}' : ''}',
                            style: Theme.of(context).textTheme.bodySmall,
                          ),
                          trailing: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Text(
                                '₹${money(uses[i]['amount_paise'] as int)}',
                                style: const TextStyle(fontWeight: FontWeight.w800, fontSize: 15),
                              ),
                              const SizedBox(width: 4),
                              const Icon(Icons.chevron_right),
                            ],
                          ),
                          onTap: () => _showExpenseSheet(uses[i], runningBalances[i]),
                        ),
                      ),
                    ),
              ],
            ),
          ),
          SafeArea(
            top: false,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(16, 8, 16, 14),
              child: SizedBox(
                width: double.infinity,
                child: FilledButton(
                  onPressed: available <= 0 ? null : spend,
                  child: const PKText('Add expense'),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
'''

OTHER_SCHEME_AI_DART = r'''// PK_OTHER_SCHEME_ENTERPRISE_V1
import 'package:flutter/material.dart';
import '../data/local_store.dart';
import '../data/register_events.dart';
import '../data/register_store.dart';
import '../security/principal_session.dart';
import '../../domain/register_accounting.dart';
import '../../features/registers/scheme_register.dart';
import '../../features/registers/sheets/register_sheet_screen.dart';
import '../../features/registers/sheets/sheet_data.dart';
import '../../features/registers/sheets/sheet_export.dart';

class OtherSchemeAiResult {
  final String reply;
  final bool openReportPreview;
  final String? reportMonth;
  final bool openSchemeScreen;
  const OtherSchemeAiResult({
    required this.reply,
    this.openReportPreview = false,
    this.reportMonth,
    this.openSchemeScreen = false,
  });
}

class _OsDraft {
  final String id;
  final String mode; // 'add_receipt' | 'add_expense' | 'choose_receipt' | 'delete' | 'update'
  String? schemeName;
  int? fundId;
  String? receiptDate;
  String? dateIso;
  int? amountPaise;
  String? reference;
  String? description;
  int? targetLedgerId;
  int? expectedBalancePaise;
  List<Map<String, dynamic>> candidates;
  String confirmToken;

  _OsDraft({
    required this.id,
    required this.mode,
    this.schemeName,
    this.fundId,
    this.receiptDate,
    this.dateIso,
    this.amountPaise,
    this.reference,
    this.description,
    this.targetLedgerId,
    this.expectedBalancePaise,
    this.candidates = const [],
    this.confirmToken = '',
  });
}

class OtherSchemeAiEngine {
  OtherSchemeAiEngine._();
  static final OtherSchemeAiEngine instance = OtherSchemeAiEngine._();

  _OsDraft? _active;
  _OsDraft? _paused;
  (String?, String?, String?)? _scope;
  bool _busy = false;
  int _seq = 0;

  void _checkScope() {
    final cur = (PrincipalSession.schoolId, PrincipalSession.googleSubject, PrincipalSession.userId);
    if (_scope != null && _scope != cur) {
      _active = null;
      _paused = null;
    }
    _scope = cur;
  }

  void clear() {
    _active = null;
    _paused = null;
  }

  static String _fmtRupees(int paise) => '₹${money(paise)}';

  static String? _extractDateIso(String raw, String todayIso) {
    final low = raw.toLowerCase();
    final isoM = RegExp(r'\b(20\d{2})-(\d{1,2})-(\d{1,2})\b').firstMatch(raw);
    if (isoM != null) {
      return '${isoM.group(1)}-${isoM.group(2)!.padLeft(2, '0')}-${isoM.group(3)!.padLeft(2, '0')}';
    }
    final dmyM = RegExp(r'\b(\d{1,2})[/\-](\d{1,2})[/\-](20\d{2})\b').firstMatch(raw);
    if (dmyM != null) {
      return '${dmyM.group(3)}-${dmyM.group(2)!.padLeft(2, '0')}-${dmyM.group(1)!.padLeft(2, '0')}';
    }
    const months = {
      'january': 1, 'jan': 1, 'जनवरी': 1,
      'february': 2, 'feb': 2, 'फरवरी': 2,
      'march': 3, 'mar': 3, 'मार्च': 3,
      'april': 4, 'apr': 4, 'अप्रैल': 4,
      'may': 5, 'मई': 5,
      'june': 6, 'jun': 6, 'जून': 6,
      'july': 7, 'jul': 7, 'जुलाई': 7,
      'august': 8, 'aug': 8, 'अगस्त': 8,
      'september': 9, 'sep': 9, 'सितंबर': 9,
      'october': 10, 'oct': 10, 'अक्टूबर': 10,
      'november': 11, 'nov': 11, 'नवंबर': 11,
      'december': 12, 'dec': 12, 'दिसंबर': 12,
    };
    final mName = RegExp(
      r'\b(\d{1,2})\s+(january|jan|february|feb|march|mar|april|apr|may|june|jun|july|jul|august|aug|september|sep|october|oct|november|nov|december|dec|जनवरी|फरवरी|मार्च|अप्रैल|मई|जून|जुलाई|अगस्त|सितंबर|अक्टूबर|नवंबर|दिसंबर)(?:\s+(20\d{2}))?',
      caseSensitive: false,
    ).firstMatch(raw);
    if (mName != null) {
      final d = int.parse(mName.group(1)!);
      final mo = months[mName.group(2)!.toLowerCase()] ?? 1;
      final yr = mName.group(3) ?? todayIso.substring(0, 4);
      return '$yr-${mo.toString().padLeft(2, '0')}-${d.toString().padLeft(2, '0')}';
    }
    if (RegExp(r'(?:^|\s)(?:आज|today)(?:\s|$)', caseSensitive: false).hasMatch(low)) {
      return todayIso;
    }
    if (RegExp(r'(?:^|\s)(?:कल|yesterday)(?:\s|$)', caseSensitive: false).hasMatch(low)) {
      final dt = DateTime.parse(todayIso).subtract(const Duration(days: 1));
      return isoDay(dt);
    }
    return null;
  }

  static int? _extractAmountPaise(String raw) {
    // Strip dates and receipt/voucher ids first so they don't look like amounts
    var s = raw
        .replaceAll(RegExp(r'\b20\d{2}-\d{1,2}-\d{1,2}\b'), ' ')
        .replaceAll(RegExp(r'\b\d{1,2}[/\-]\d{1,2}[/\-]20\d{2}\b'), ' ')
        .replaceAll(
          RegExp(
            r'\b\d{1,2}\s+(?:january|jan|february|feb|march|mar|april|apr|may|june|jun|july|jul|august|aug|september|sep|october|oct|november|nov|december|dec|जनवरी|फरवरी|मार्च|अप्रैल|मई|जून|जुलाई|अगस्त|सितंबर|अक्टूबर|नवंबर|दिसंबर)(?:\s+20\d{2})?',
            caseSensitive: false,
          ),
          ' ',
        )
        .replaceAll(RegExp(r'(?:receipt|रसीद|वाउचर|voucher|utr|ref|#)\s*(?:no\.?|नंबर)?\s*#?[a-z0-9\-]+', caseSensitive: false), ' ');

    final hazaarM = RegExp(r'(\d+(?:\.\d+)?)\s*(?:हजार|हज़ार|hazaar|hazar|k)\b', caseSensitive: false).firstMatch(s);
    if (hazaarM != null) {
      final val = double.tryParse(hazaarM.group(1)!);
      if (val != null) return (val * 1000 * 100).round();
    }
    final lakhM = RegExp(r'(\d+(?:\.\d+)?)\s*(?:लाख|lakh|lac)\b', caseSensitive: false).firstMatch(s);
    if (lakhM != null) {
      final val = double.tryParse(lakhM.group(1)!);
      if (val != null) return (val * 100000 * 100).round();
    }
    final numM = RegExp(r'(?:₹|rs\.?|रुपये|रुपए)?\s*(\d+(?:,\d+)*(?:\.\d{1,2})?)').firstMatch(s);
    if (numM != null) {
      final clean = numM.group(1)!.replaceAll(',', '');
      try {
        return decimalUnits(clean, 2);
      } catch (_) {}
    }
    return null;
  }

  static String? _extractVoucherOrRef(String raw) {
    final m = RegExp(r'(?:वाउचर|voucher|utr|ref(?:erence)?)\s*(?:no\.?|नंबर)?\s*#?:?\s*([A-Za-z0-9\-/]+)', caseSensitive: false).firstMatch(raw);
    return m?.group(1);
  }

  static int? _extractReceiptId(String raw) {
    final m = RegExp(r'(?:receipt|रसीद)\s*(?:no\.?|नंबर)?\s*#?(\d+)', caseSensitive: false).firstMatch(raw);
    return m != null ? int.tryParse(m.group(1)!) : null;
  }

  String? _matchScheme(String raw, List<Map<String, dynamic>> funds) {
    final low = raw.toLowerCase();
    String? best;
    var bestScore = 0;
    for (final f in funds) {
      final name = '${f['scheme_name']}';
      final nl = name.toLowerCase();
      if (low.contains(nl)) return name;
      final tokens = nl.split(RegExp(r'\s+')).where((t) => t.length >= 3).toList();
      var score = 0;
      for (final t in tokens) {
        if (low.contains(t)) score++;
      }
      if (score > bestScore) {
        bestScore = score;
        best = name;
      }
    }
    return bestScore > 0 ? best : null;
  }

  String _extractNewSchemeName(String raw) {
    final m = RegExp(r'^(.{2,45}?)\s+(?:में|का|के|की|grant|फंड)\b', caseSensitive: false).firstMatch(raw.trim());
    if (m != null) {
      return m.group(1)!.replaceAll(RegExp(r'^(?:अन्य\s*योजना|other\s*scheme|new\s*scheme)\s*', caseSensitive: false), '').trim();
    }
    return 'Other Scheme';
  }

  bool _looksLikeOtherScheme(String raw, List<Map<String, dynamic>> funds) {
    if (_active != null || _paused != null) return true;
    final low = raw.toLowerCase();
    // Exclude MDM heads explicitly
    if (RegExp(r'(?:चावल|rice|chawal|रागी|ragi|कुकिंग|cooking|अंडा|egg|फल|fruit|आयरन|iron|ifa|चखना|chakhna|attendance|हाजिरी|छुट्टी|holiday)', caseSensitive: false).hasMatch(low)) {
      return false;
    }
    if (RegExp(r'(?:other\s*scheme|अन्य\s*योजना|grant|ग्रांट|maintenance|library|खेलो\s*झारखंड|मानदेय|बर्तन|मरम्मत|mme|receipt\s*#?\d+|वाउचर|voucher)', caseSensitive: false).hasMatch(low)) {
      return true;
    }
    return _matchScheme(raw, funds) != null;
  }

  Future<OtherSchemeAiResult?> handleInput(
    String raw, {
    required RegisterStore store,
    required String todayIso,
  }) async {
    if (!PrincipalSession.valid || !PrincipalSession.paid) return null;
    _checkScope();
    final trimmed = raw.trim();
    if (trimmed.isEmpty) return null;
    final low = trimmed.toLowerCase();
    final fy = RegisterStore.fiscalYear(todayIso);
    final funds = await store.funds(fy);

    if (!_looksLikeOtherScheme(trimmed, funds)) return null;

    // 1. Dismiss / "Ho gaya" — never posts financial entry!
    if (RegExp(r'^(?:हो गया|ho gaya|बस|done|छोड़ो|cancel|रद्द|mat karo|मत करो)$', caseSensitive: false).hasMatch(low)) {
      if (_active != null || _paused != null) {
        _active = null;
        _paused = null;
        return const OtherSchemeAiResult(
          reply: 'ठीक है, अधूरी एंट्री बंद कर दी गई है (कोई डेटा सेव नहीं हुआ)। और किस कार्य में मदद करूं?',
        );
      }
      return null;
    }

    // 2. "Kahan the hum?" -> summarize paused draft
    if (RegExp(r'(?:कहां थे हम|कहाँ थे हम|kahan the hum|where were we)', caseSensitive: false).hasMatch(low)) {
      final d = _paused ?? _active;
      if (d == null) {
        return const OtherSchemeAiResult(reply: 'अभी कोई अधूरी या पॉज़ की गई योजना एंट्री नहीं है।');
      }
      return OtherSchemeAiResult(
        reply: 'हम ${d.schemeName ?? "अन्य योजना"} (${d.mode == "add_expense" ? "खर्च" : "प्राप्ति"}, '
            '${d.amountPaise != null ? _fmtRupees(d.amountPaise!) : "राशि बाकी"}'
            '${d.dateIso != null ? ", ${d.dateIso}" : ""}) पर थे। क्या इसे आगे बढ़ाएं?',
      );
    }

    // 3. Resume paused draft
    if (_paused != null && _active == null && RegExp(r'(?:वापस|resume|continue|हाँ|हां|yes|haan|चलो)', caseSensitive: false).hasMatch(low)) {
      final p = _paused!;
      _paused = null;
      // Re-validate balance on resume
      if (p.fundId != null) {
        final match = funds.where((f) => f['id'] == p.fundId).toList();
        if (match.isEmpty) {
          return const OtherSchemeAiResult(reply: 'माफ़ कीजिए, यह रसीद अब सक्रिय नहीं है।');
        }
        final avail = (match.first['amount_paise'] as int) - (match.first['spent_paise'] as int);
        if (p.amountPaise != null && p.amountPaise! > avail) {
          return OtherSchemeAiResult(
            reply: 'शेष राशि बदल गई है (उपलब्ध: ${_fmtRupees(avail)}), इसलिए ${_fmtRupees(p.amountPaise!)} सेव नहीं हो सकता। नई राशि बताएं?',
          );
        }
      }
      _active = p;
      return OtherSchemeAiResult(reply: _previewText(p));
    }

    // 4. Pause current draft if user explicitly says "save mat karna" / "pehle ... dikhao"
    final wantsPause = RegExp(r'(?:अभी सेव मत|save mat|abhi save mat|पहले .* दिखा|pehle .* dikhao|balance dikhao)', caseSensitive: false).hasMatch(low);
    if (_active != null && wantsPause) {
      _paused = _active;
      _active = null;
      final readRes = await _handleRead(trimmed, store, funds, todayIso);
      if (readRes != null) {
        final pDesc = _paused!.description ?? (_paused!.mode == 'add_expense' ? 'खर्च' : 'प्राप्ति');
        return OtherSchemeAiResult(
          reply: '${readRes.reply}\n\n$pDesc वाली एंट्री पर वापस चलें?',
        );
      }
    }

    // 5. Handle active draft confirmation / correction / slot fill
    if (_active != null && !wantsPause) {
      final d = _active!;
      // Correction like "Nahi, 22 hazaar"
      if (RegExp(r'(?:नहीं|नही|nahi|no|बदल|change)', caseSensitive: false).hasMatch(low)) {
        final newAmt = _extractAmountPaise(trimmed);
        final newDate = _extractDateIso(trimmed, todayIso);
        final newRef = _extractVoucherOrRef(trimmed);
        if (newAmt != null || newDate != null || newRef != null) {
          if (newAmt != null) d.amountPaise = newAmt;
          if (newDate != null) d.dateIso = newDate;
          if (newRef != null) d.reference = newRef;
          d.confirmToken = 'tok_${++_seq}'; // invalidate prior confirmation!
          return OtherSchemeAiResult(reply: _previewText(d));
        }
      }
      // Choose receipt from ambiguity list
      if (d.mode == 'choose_receipt') {
        final chosenId = _extractReceiptId(trimmed);
        Map<String, dynamic>? picked;
        if (chosenId != null) {
          picked = d.candidates.where((c) => c['id'] == chosenId).firstOrNull;
        }
        if (picked != null) {
          d.fundId = picked['id'] as int;
          d.receiptDate = picked['receipt_date'] as String;
          d.expectedBalancePaise = (picked['amount_paise'] as int) - (picked['spent_paise'] as int);
          final next = _OsDraft(
            id: d.id,
            mode: 'add_expense',
            schemeName: d.schemeName,
            fundId: d.fundId,
            receiptDate: d.receiptDate,
            dateIso: d.dateIso,
            amountPaise: d.amountPaise,
            description: d.description,
            reference: d.reference,
            expectedBalancePaise: d.expectedBalancePaise,
            confirmToken: 'tok_${++_seq}',
          );
          _active = next;
          return OtherSchemeAiResult(reply: _previewText(next));
        }
      }
      // Explicit confirm
      if (RegExp(r'^(?:हां|हाँ|हा|जी|yes|haan|haa|ok|save|सेव कर दो|सेव करो|कर दो)$', caseSensitive: false).hasMatch(low)) {
        return await _commitDraft(d, store, todayIso);
      }
    }

    // 6. Report intent
    if (RegExp(r'(?:रिपोर्ट|report|pdf|एक्सपोर्ट|export)', caseSensitive: false).hasMatch(low)) {
      final month = '${fy.substring(0, 4)}-04';
      return OtherSchemeAiResult(
        reply: 'FY $fy की अन्य योजना रिपोर्ट तैयार है — Preview खुल रहा है (Share / PDF के लिए रिपोर्ट बटन दबाएं)।',
        openReportPreview: true,
        reportMonth: month,
      );
    }

    // 7. Read-only queries (balance, receipts, expenses, voucher)
    if (RegExp(r'(?:कितना|कितने|बैलेंस|balance|दिखाओ|बताओ|show|लिस्ट|list|कब|वाउचर|voucher)', caseSensitive: false).hasMatch(low) &&
        !RegExp(r'(?:जोड़|एंट्री|add|प्राप्त|मिले|आए|आये|खर्च हुए|लगे|spent|डिलीट|delete|रिवर्स|reverse|बदल|update)', caseSensitive: false).hasMatch(low)) {
      return await _handleRead(trimmed, store, funds, todayIso);
    }

    // 8. Delete / Reverse intent
    if (RegExp(r'(?:डिलीट|हटा|delete|रिवर्स|reverse|cancel entry)', caseSensitive: false).hasMatch(low)) {
      final recId = _extractReceiptId(trimmed);
      final amt = _extractAmountPaise(trimmed);
      final scheme = _matchScheme(trimmed, funds);
      final matches = funds.where((f) {
        if (recId != null && f['id'] != recId) return false;
        if (scheme != null && f['scheme_name'] != scheme) return false;
        if (amt != null && f['amount_paise'] != amt) return false;
        return true;
      }).toList();
      if (matches.isEmpty) {
        return const OtherSchemeAiResult(
          reply: 'डिलीट/रिवर्स करने के लिए सटीक रसीद या खर्च नहीं मिला। कृपया रसीद नंबर (#ID) या योजना का नाम बताएं।',
        );
      }
      if (matches.length > 1) {
        final listTxt = matches.map((m) => 'Receipt #${m['id']} (${m['receipt_date']}, ${_fmtRupees(m['amount_paise'] as int)})').join('\n');
        return OtherSchemeAiResult(
          reply: 'एक से ज़्यादा प्रविष्टियाँ मिलीं — कौन-सी रिवर्स करनी है?\n$listTxt',
        );
      }
      final target = matches.single;
      _active = _OsDraft(
        id: 'd_${++_seq}',
        mode: 'delete',
        schemeName: '${target['scheme_name']}',
        fundId: target['id'] as int,
        targetLedgerId: target['ledger_id'] as int,
        dateIso: '${target['receipt_date']}',
        amountPaise: target['amount_paise'] as int,
        confirmToken: 'tok_${++_seq}',
      );
      return OtherSchemeAiResult(
        reply: 'क्या आप ${target['scheme_name']} की Receipt #${target['id']} (${target['receipt_date']}, ${_fmtRupees(target['amount_paise'] as int)}) को Cashbook सहित रिवर्स करना चाहते हैं? (हां / नहीं)',
      );
    }

    // 9. Expense intent ("में 5 December को electrical repair pe 6500 lage")
    if (RegExp(r'(?:खर्च|लगे|लगा|पेमेंट|payment|spent|repair|खरीद|expense|भुगतान)', caseSensitive: false).hasMatch(low)) {
      final scheme = _matchScheme(trimmed, funds);
      final amt = _extractAmountPaise(trimmed);
      final dt = _extractDateIso(trimmed, todayIso) ?? todayIso;
      final vRef = _extractVoucherOrRef(trimmed);
      final recId = _extractReceiptId(trimmed);

      if (scheme == null && recId == null) {
        return const OtherSchemeAiResult(reply: 'यह खर्च किस योजना से करना है? (जैसे: School Maintenance Grant)');
      }
      final eligible = funds.where((f) {
        if (recId != null) return f['id'] == recId;
        if (scheme != null && f['scheme_name'] != scheme) return false;
        final avail = (f['amount_paise'] as int) - (f['spent_paise'] as int);
        return avail > 0;
      }).toList();

      if (eligible.isEmpty) {
        return OtherSchemeAiResult(reply: '${scheme ?? "इस योजना"} में खर्च के लिए कोई शेष राशि उपलब्ध नहीं है।');
      }
      if (eligible.length > 1 && recId == null) {
        final choices = eligible.map((f) {
          final avail = (f['amount_paise'] as int) - (f['spent_paise'] as int);
          return '• Receipt #${f['id']} (${f['receipt_date']}, प्राप्त ${_fmtRupees(f['amount_paise'] as int)}, उपलब्ध ${_fmtRupees(avail)})';
        }).join('\n');
        _active = _OsDraft(
          id: 'd_${++_seq}',
          mode: 'choose_receipt',
          schemeName: scheme,
          dateIso: dt,
          amountPaise: amt,
          description: trimmed,
          reference: vRef,
          candidates: eligible,
        );
        return OtherSchemeAiResult(
          reply: '$scheme में एक से ज़्यादा रसीदें हैं — किस रसीद से खर्च करना है?\n$choices',
        );
      }

      final target = eligible.single;
      final avail = (target['amount_paise'] as int) - (target['spent_paise'] as int);
      if (amt == null || amt <= 0) {
        return const OtherSchemeAiResult(reply: 'कृपया खर्च की सटीक राशि (₹) बताएं।');
      }
      if (amt > avail) {
        return OtherSchemeAiResult(
          reply: 'खर्च राशि (${_fmtRupees(amt)}) उपलब्ध शेष (${_fmtRupees(avail)}) से अधिक है।',
        );
      }
      final rDate = '${target['receipt_date']}';
      if (dt.compareTo(rDate) < 0) {
        return OtherSchemeAiResult(
          reply: 'खर्च की तारीख ($dt) रसीद की तारीख ($rDate) से पहले नहीं हो सकती।',
        );
      }
      final d = _OsDraft(
        id: 'd_${++_seq}',
        mode: 'add_expense',
        schemeName: '${target['scheme_name']}',
        fundId: target['id'] as int,
        receiptDate: rDate,
        dateIso: dt,
        amountPaise: amt,
        description: trimmed,
        reference: vRef,
        expectedBalancePaise: avail,
        confirmToken: 'tok_${++_seq}',
      );
      _active = d;
      return OtherSchemeAiResult(reply: _previewText(d));
    }

    // 10. Receipt intent ("Maintenance grant mein 20 hazaar aaye, 2 December 2026 ki entry karo")
    if (RegExp(r'(?:प्राप्त|आए|आये|आया|मिला|मिले|जमा|received|add|entry|एंट्री)', caseSensitive: false).hasMatch(low)) {
      final scheme = _matchScheme(trimmed, funds) ?? _extractNewSchemeName(trimmed);
      final amt = _extractAmountPaise(trimmed);
      final dt = _extractDateIso(trimmed, todayIso);
      final ref = _extractVoucherOrRef(trimmed);
      if (amt == null || amt <= 0) {
        return OtherSchemeAiResult(reply: '$scheme में कितने रुपये (₹) प्राप्त हुए हैं?');
      }
      if (dt == null) {
        return OtherSchemeAiResult(reply: '$scheme में ${_fmtRupees(amt)} किस तारीख (Date) को प्राप्त हुए हैं?');
      }
      final d = _OsDraft(
        id: 'd_${++_seq}',
        mode: 'add_receipt',
        schemeName: scheme,
        dateIso: dt,
        amountPaise: amt,
        reference: ref,
        confirmToken: 'tok_${++_seq}',
      );
      _active = d;
      return OtherSchemeAiResult(reply: _previewText(d));
    }

    return null;
  }

  String _previewText(_OsDraft d) {
    if (d.mode == 'add_receipt') {
      return 'Preview: ${d.schemeName} • ${d.dateIso} • प्राप्त ${_fmtRupees(d.amountPaise ?? 0)}'
          '${d.reference != null ? " • UTR: ${d.reference}" : ""} — इसको save कर दूं?';
    }
    if (d.mode == 'add_expense') {
      return 'Preview: ${d.schemeName} (Receipt #${d.fundId}) • ${d.dateIso} • खर्च ${_fmtRupees(d.amountPaise ?? 0)}'
          '${d.reference != null ? " • वाउचर: ${d.reference}" : ""} — इसको save कर दूं?';
    }
    return 'Preview तैयार है — सेव कर दूं?';
  }

  Future<OtherSchemeAiResult?> _handleRead(
    String raw,
    RegisterStore store,
    List<Map<String, dynamic>> funds,
    String todayIso,
  ) async {
    final scheme = _matchScheme(raw, funds);
    if (scheme != null) {
      final sRows = funds.where((f) => f['scheme_name'] == scheme).toList();
      final avail = sRows.fold<int>(0, (s, r) => s + (r['amount_paise'] as int) - (r['spent_paise'] as int));
      final rec = sRows.fold<int>(0, (s, r) => s + (r['opening_paise'] as int) + (r['received_in_fy'] as int));
      final spent = sRows.fold<int>(0, (s, r) => s + (r['spent_in_fy'] as int));
      return OtherSchemeAiResult(
        reply: '$scheme का उपलब्ध शेष ${_fmtRupees(avail)} है (प्राप्त: ${_fmtRupees(rec)}, खर्च: ${_fmtRupees(spent)})।',
      );
    }
    final totalAvail = funds.fold<int>(0, (s, r) => s + (r['amount_paise'] as int) - (r['spent_paise'] as int));
    return OtherSchemeAiResult(
      reply: 'सभी अन्य योजनाओं का कुल उपलब्ध शेष ${_fmtRupees(totalAvail)} है (${funds.length} रसीदें)।',
    );
  }

  Future<OtherSchemeAiResult> _commitDraft(_OsDraft d, RegisterStore store, String todayIso) async {
    if (_busy) {
      return const OtherSchemeAiResult(reply: 'कृपया प्रतीक्षा करें, पिछली प्रविष्टि सेव हो रही है...');
    }
    _busy = true;
    try {
      if (d.mode == 'add_receipt') {
        await store.addFund(
          date: d.dateIso!,
          scheme: d.schemeName!,
          category: 'other',
          amount: d.amountPaise!,
          source: 'government',
          reference: d.reference ?? '',
        );
        _active = null;
        RegisterEvents.notify();
        return OtherSchemeAiResult(
          reply: 'सेव हो गया! ${d.schemeName} (${d.dateIso}) में ${_fmtRupees(d.amountPaise!)} दर्ज कर दिए गए हैं।',
        );
      }
      if (d.mode == 'add_expense') {
        final fy = RegisterStore.fiscalYear(todayIso);
        final freshFunds = await store.funds(fy);
        final match = freshFunds.where((f) => f['id'] == d.fundId).toList();
        if (match.isEmpty) {
          _active = null;
          return const OtherSchemeAiResult(reply: 'यह रसीद अब उपलब्ध नहीं है।');
        }
        final avail = (match.first['amount_paise'] as int) - (match.first['spent_paise'] as int);
        if (d.amountPaise! > avail) {
          _active = null;
          return OtherSchemeAiResult(
            reply: 'बैलेंस बदल गया है (उपलब्ध: ${_fmtRupees(avail)}), इसलिए खर्च सेव नहीं किया गया।',
          );
        }
        await store.useFund(
          d.fundId!,
          date: d.dateIso!,
          amount: d.amountPaise!,
          description: d.description ?? d.schemeName!,
          reference: d.reference ?? '',
        );
        _active = null;
        RegisterEvents.notify();
        return OtherSchemeAiResult(
          reply: 'सेव हो गया! ${d.schemeName} (Receipt #${d.fundId}) से ${d.dateIso} को ${_fmtRupees(d.amountPaise!)} खर्च दर्ज कर दिया गया है।',
        );
      }
      if (d.mode == 'delete') {
        try {
          await store.reversePayment(d.targetLedgerId!, 'Voice confirmed reversal');
          _active = null;
          RegisterEvents.notify();
          return OtherSchemeAiResult(
            reply: 'रिवर्स हो गया! Receipt #${d.fundId} (${_fmtRupees(d.amountPaise!)}) Cashbook सहित रिवर्स कर दी गई है।',
          );
        } catch (e) {
          _active = null;
          return OtherSchemeAiResult(
            reply: 'सीधे रिवर्स नहीं हो सका ($e)। कृपया Other Schemes स्क्रीन पर जाकर पहले जुड़े खर्च/बैंक स्टेटमेंट की समीक्षा करें।',
            openSchemeScreen: true,
          );
        }
      }
      return const OtherSchemeAiResult(reply: 'कोई सक्रिय प्रविष्टि नहीं है।');
    } catch (e) {
      return OtherSchemeAiResult(reply: 'सेव नहीं हो सका: $e');
    } finally {
      _busy = false;
    }
  }
}
'''


def patch_repo(root: Path) -> None:
    app = root / "apps" / "teacher_flutter"
    lib = app / "lib"
    sr_path = lib / "features" / "registers" / "scheme_register.dart"
    rs_path = lib / "core" / "data" / "register_store.dart"
    va_path = lib / "features" / "assistant" / "poshankosh_voice_assistant.dart"
    ai_path = lib / "core" / "assistant" / "other_scheme_ai_engine.dart"

    for req in (sr_path, rs_path, va_path):
        if not req.is_file():
            raise SystemExit(f"Expected source file missing: {req}")

    rs_txt = rs_path.read_text(encoding="utf-8")
    for sym in ("addFund(", "useFund(", "funds(", "fundUses(", "reversePayment("):
        if sym not in rs_txt:
            raise SystemExit(f"Incompatible RegisterStore: missing {sym}")

    # 1. Write approved 3-screen scheme_register.dart (idempotent)
    if MARKER not in sr_path.read_text(encoding="utf-8"):
        sr_path.write_text(SCHEME_REGISTER_DART, encoding="utf-8")
        print(f"PATCHED: {sr_path.relative_to(root)} (3-screen Other Scheme UI)")
    else:
        print(f"ALREADY PATCHED: {sr_path.relative_to(root)}")

    # 2. Write shared OtherSchemeAiEngine
    ai_path.parent.mkdir(parents=True, exist_ok=True)
    ai_path.write_text(OTHER_SCHEME_AI_DART, encoding="utf-8")
    print(f"WROTE: {ai_path.relative_to(root)}")

    # 3. Wire OtherSchemeAiEngine into poshankosh_voice_assistant.dart (idempotent)
    va_txt = va_path.read_text(encoding="utf-8")
    if MARKER not in va_txt:
        imp_line = "import '../../core/assistant/other_scheme_ai_engine.dart';"
        if imp_line not in va_txt:
            va_txt = imp_line + "\n" + va_txt

        hook_anchor = "// PK_TOP_HANDLE_HOOK (Full Master Router at VERY TOP of _handleInput)"
        if hook_anchor not in va_txt:
            raise SystemExit(
                "Anchor '// PK_TOP_HANDLE_HOOK' not found in poshankosh_voice_assistant.dart; "
                "run poshankosh_voice_memory_enterprise_patch.py first."
            )

        wire_block = (
            f"{hook_anchor}\n"
            f"    {MARKER}\n"
            "    if (PrincipalSession.valid && PrincipalSession.paid) {\n"
            "      final _osRes = await OtherSchemeAiEngine.instance.handleInput(raw, store: widget.store, todayIso: _iso(DateTime.now()));\n"
            "      if (_osRes != null) {\n"
            "        await _botSay(_osRes.reply);\n"
            "        if (_osRes.openReportPreview && mounted) {\n"
            "          Navigator.push(context, MaterialPageRoute(builder: (_) => RegisterSheetScreen(kind: 'scheme', title: 'अन्य योजना पंजी / Other Schemes', month: _osRes.reportMonth ?? _iso(DateTime.now()).substring(0, 7))));\n"
            "        } else if (_osRes.openSchemeScreen && mounted) {\n"
            "          Navigator.push(context, MaterialPageRoute(builder: (_) => const SchemeRegisterScreen()));\n"
            "        }\n"
            "        return;\n"
            "      }\n"
            "    }"
        )
        va_txt = va_txt.replace(hook_anchor, wire_block, 1)
        va_path.write_text(va_txt, encoding="utf-8")
        print(f"PATCHED: {va_path.relative_to(root)} (OtherSchemeAiEngine wired)")
    else:
        print(f"ALREADY PATCHED: {va_path.relative_to(root)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True, help="Path to poshankosh-main root")
    args = ap.parse_args()
    patch_repo(Path(args.root).resolve())
    print("OTHER_SCHEME_ENTERPRISE_V1_APPLIED")


if __name__ == "__main__":
    main()