import fs from 'node:fs/promises';
import { FileBlob, SpreadsheetFile } from '@oai/artifact-tool';

const source = 'C:/Users/theek/Downloads/FYP Journal.xlsx';
const out = 'C:/Users/theek/Downloads/Projects/PR_Risk_Main/outputs/theekshana_journal_20260928';
const wb = await SpreadsheetFile.importXlsx(await FileBlob.load(process.argv[2]==='verify' ? `${out}/FYP Journal - Theekshana - Revised.xlsx` : source));
console.log((await wb.inspect({kind:'workbook,sheet',maxChars:2500})).ndjson);
if (process.argv[2] === 'verify') {
  const sheet=wb.worksheets.getItem('Theekshana');
  if(sheet.getRange('A2').values[0][0]!=='20–27 September\n2026')throw new Error('Journal period changed');
  if(sheet.getRange('G2:G3').values.flat().join(',')!=='Done,Done')throw new Error('Expected two journal entries');
  if(sheet.getRange('D3').values[0][0].includes('87')!==true)throw new Error('Comparison results missing');
  console.log((await wb.inspect({kind:'table',range:'Theekshana!A1:G3',include:'values,formulas',maxChars:3000})).ndjson);
  const png=await wb.render({sheetName:'Theekshana',range:'A1:G4',scale:1,format:'png'});
  await fs.writeFile(`${out}/final_check.png`,new Uint8Array(await png.arrayBuffer()));
  console.log('Saved workbook reopened and requested cells verified.');
}
if (process.argv[2] === 'compact') {
  const sheet=wb.worksheets.getItem('Theekshana');
  sheet.getRange('A1:G3').clear({applyTo:'all'});
  sheet.getRange('A1:G3').values=[
    ['Date','Work','Type','Results','Questions Emerges','Detailed Explanation of Work','Status'],
    ['20–27 September\n2026','PR-SZZ algorithm implementation and pipeline integration','Task',
     'Implemented PR-SZZ with PR metadata collection, fix selection, filtering, merge reconstruction and MongoDB storage. Added regression tests and support for separate SZZ/PR-SZZ comparison runs.',
     'How should missing PR links and ambiguous merge histories be handled? Are the 50-file and 1,000-line limits suitable for all projects?',
     'Reviewed the existing SZZ pipeline and added pull-request context to trace suspected bug-introducing commits. Collected complete PR commit lists, discussions and reviews, linked them to Jira bug reports, and selected fixing PRs and commits using references, assignees and dates. Added reconstruction for merged, rebased and squashed PRs.\n\nImplemented filters for unrelated files, comments, imports, whitespace and commits made after the bug report or fixing PR opened. Added selected mode to keep one eligible suspect and all mode to keep every eligible suspect. Integrated the results with MongoDB and PR mapping, preserved file/issue evidence, and added tests for filters, merge strategies and failure handling.',
     'Done'],
    [null,'HBase result comparison and investigation of the lower PR-SZZ count','Task',
     'PR-SZZ (all): 87 bug-inducing PRs, 24,307 result records and 6,389 unique introducing commits. Baseline SZZ: 822 PRs, 37,052 records and 9,728 unique introducing commits.',
     'Does PR-SZZ improve label accuracy? How much coverage changes with selected versus all, different size limits, or improved commit-to-PR mapping?',
     'Checked the completed HBase runs in MongoDB and compared their counts with the implementation. Confirmed that a result record represents an introducing-commit/fixing-commit/issue relationship, so record counts are not unique commit counts.\n\nExplained that all retains every suspect remaining after filtering; selected keeps one, preferring linked PR evidence and then recency. The recorded PR-SZZ run removed 8,225 file occurrences and rejected 11,964 suspect occurrences. Only 98 introducing commit IDs matched collected PR commit/merge IDs, compared with 888 for baseline. Documented these findings and examples for the team. The lower count alone does not establish higher accuracy; manual review and coverage checks remain necessary.',
     'Done'],
  ];
  sheet.mergeCells('A2:A3');
  sheet.getRange('A1:G3').format={font:{name:'Arial',size:10,color:'#000000'},wrapText:true,verticalAlignment:'top',horizontalAlignment:'left',borders:{preset:'all',style:'thin',color:'#9B9B9B'}};
  sheet.getRange('A1:G1').format={fill:'#93C47D',font:{name:'Arial',size:10,bold:true,color:'#000000'},wrapText:true,horizontalAlignment:'center',verticalAlignment:'center',rowHeight:38.25,borders:{preset:'all',style:'thin',color:'#000000'}};
  for(const [col,width] of [['A',21],['B',32.38],['C',12],['D',41],['E',30],['F',104.5],['G',13]]) sheet.getRange(`${col}1:${col}3`).format.columnWidth=width;
  sheet.getRange('A2:A3').format.horizontalAlignment='center';
  sheet.getRange('C2:C3').format.horizontalAlignment='center';
  sheet.getRange('G2:G3').format.horizontalAlignment='center';
  sheet.getRange('G2:G3').format.font.bold=true;
  sheet.getRange('A2:G3').format.rowHeight=110;
  sheet.getRange('C2:C3').dataValidation={rule:{type:'list',values:['Task','Decision','Problem']}};
  sheet.getRange('G2:G3').dataValidation={rule:{type:'list',values:['Done','Taken','Solved','Open']}};
  sheet.freezePanes.freezeRows(1);
  wb.recalculate();
  console.log((await wb.inspect({kind:'table',range:'Theekshana!A1:G3',include:'values,formulas',maxChars:3000})).ndjson);
  const png=await wb.render({sheetName:'Theekshana',range:'A1:G3',scale:1,format:'png'});
  await fs.writeFile(`${out}/compact.png`,new Uint8Array(await png.arrayBuffer()));
  await (await SpreadsheetFile.exportXlsx(wb)).save(`${out}/FYP Journal - Theekshana - Revised.xlsx`);
  console.log('Saved two detailed entries for 20–27 September 2026.');
}
if (process.argv[2] === 'inspect') {
  console.log((await wb.inspect({kind:'computedStyle',sheetId:'Thejitha',range:'A1:G3',maxChars:5000})).ndjson);
  console.log((await wb.inspect({kind:'table',range:'Theekshana!A1:G4',include:'values,formulas',maxChars:1800})).ndjson);
  const png = await wb.render({sheetName:'Thejitha',range:'A1:G6',scale:1,format:'png'});
  await fs.writeFile(`${out}/reference.png`,new Uint8Array(await png.arrayBuffer()));
}
if (process.argv[2] === 'build') {
  const reference = wb.worksheets.getItem('Thejitha');
  const sheet = wb.worksheets.getItem('Theekshana');
  const preservedNames = ['Harsha','Susaru','Thejitha','Decisions Taken','Meetings'];
  const before = preservedNames.map(name => JSON.stringify(wb.worksheets.getItem(name).getUsedRange().values));
  const entries = [
    ['Reviewed the existing SZZ pipeline','Task','Identified how bug fixes become suspected introducing commits and PR labels.',null,'Traced the flow from Jira bug reports through Git blame, MongoDB result storage and PR mapping. This established which parts could be reused and where pull-request context needed to be added.','Done'],
    ['Added complete PR metadata collection','Task','PR-SZZ can use commit lists, discussions, reviews, references and branch information.',null,'Built paginated collection for merged PRs. Added handling for API limits, incomplete responses and resuming collection. Complete commit lists are needed because missing inner commits can break merge reconstruction.','Done'],
    ['Linked Jira bug reports to pull requests','Task','Fixes can be located through PR context as well as commit messages.',null,'Used Jira keys and repository-specific references in PR text, commits and discussions. Kept Jira issue identifiers separate from GitHub PR numbers so similar numbers do not create false links.','Done'],
    ['Selected a fixing PR and fixing commit for each bug','Task','PR-SZZ chooses one fixing commit per issue.',null,'Ranked linked PRs using reference links, assignees and date proximity. Scored fixing commits using the issue key, fixing words, issue summary and assignee. Used commit-message discovery when no PR was linked. Baseline SZZ can analyze several matching fixes for one issue.','Done'],
    ['Reconstructed merged, rebased and squashed PRs','Task','Original PR commits can be associated with commits in repository history.',null,'Preserved unchanged commit IDs, matched rebased commits when unambiguous and connected squash commits to their inner PR commits. Added fetching for missing PR heads and rejection of ambiguous mappings.','Done'],
    ['Implemented the fix-base and file filters','Task','Blame uses the history before the fixing PR and focuses on relevant files.',null,'The f1 rule moves the comparison base outside the fixing PR. The f2 rule keeps files changed by that PR. The f3 rule narrows to one inner commit\'s files only when that commit has uniquely stronger fixing evidence.','Done'],
    ['Filtered changed lines and handled added-only fixes','Task','Comments, imports and whitespace are excluded from candidate line evidence.',null,'Added token-based line filtering while retaining strings. When a fix only adds code inside an existing method, the old method body can be traced. New methods have no old body to blame, and unsupported file types are reported.','Done'],
    ['Added the time-based suspect filter','Task','Commits made too late to explain the reported bug are excluded.',null,'A suspect must predate both the bug report and the fixing PR opening date, where a fixing PR is known. Commits belonging to the fixing PR are also rejected. For example, a commit made after the report cannot explain a bug already reported.','Done'],
    ['Implemented selected and all suspect modes','Task','The recorded HBase run uses all. Both modes retain the same earlier filters.',null,'Selected keeps one eligible suspect per issue/fix, preferring linked PR evidence and then recency. All keeps every eligible suspect. If blame finds X, Y and Z but Z fails the time filter, all keeps X and Y; selected keeps one of them. Neither restores Z.','Done'],
    ['Added configurable limits for large fixes','Task','Fixes above 50 files or 1,000 changed lines are skipped and recorded.',null,'Applied the limits after file filtering to avoid tracing very broad fixes. These are engineering defaults in this project. Their effect on coverage still needs a sensitivity check.','Done'],
    ['Preserved file evidence and issue links in MongoDB','Task','Results use one record per introducing commit, fixing commit and issue.',null,'Combined file paths and evidence for each relationship instead of letting the last file overwrite earlier evidence. Kept a common result schema so the existing PR mapper can read both algorithms.','Done'],
    ['Integrated comparison runs and PR mapping','Task','Baseline SZZ and PR-SZZ can run on aligned inputs in separate databases.',null,'Added pipeline method selection and separate experiment outputs. Extended mapping to use reconstructed introducing PR numbers when rebased commit IDs differ. Run signatures and completion checks prevent failed or stale results from being reused as completed label runs.','Done'],
    ['Added regression tests for PR-SZZ and the pipeline','Task','Tests cover collection, filters, merge strategies, storage and failure handling.',null,'Added controlled repository examples for linked fixes, temporal selection, all mode, added-only fixes, squash/rebase mapping and preservation of multiple files and issues. These cases provide repeatable checks for label logic and pipeline integration.','Done'],
    ['Compared the completed HBase results in MongoDB','Task','PR-SZZ: 87 inducing PRs. Baseline: 822. See Table 1.',null,'Checked both completed experiment databases and separated result records from distinct commits. PR-SZZ has 24,307 records and 6,389 distinct introducing commits; baseline has 37,052 records and 9,728 distinct introducing commits.','Done'],
    ['Explained why all still produces fewer PRs','Problem','All keeps suspects after filtering. It does not disable PR-SZZ filters.',null,'The run recorded 8,225 file-removal events and 11,964 rejected suspect occurrences. Only 98 PR-SZZ introducing commits matched collected PR commit/merge IDs, versus 888 for baseline. These findings explain the counts but do not identify the exact cause of every missing PR.','Solved'],
    ['Documented the findings for the team','Task','Created a short comparison note with definitions, metrics and examples.',null,'Explained fixing and introducing commits, the filter sequence, and selected versus all. Clarified that fewer labels do not establish higher accuracy and that this implementation is a project adaptation of PR-SZZ.','Done'],
    ['Determine whether PR-SZZ improves label quality','Problem','Implementation and completed runs are available. Accuracy is not yet established.','Which positives, negatives and disagreements should we manually review?','Sample disagreements and trace each label back to the report, fix and blamed code. The 87-versus-822 result alone cannot show which method is correct. PR-SZZ also has no refactoring detector, so noise can remain.','Open'],
    ['Assess coverage loss before selecting final training labels','Problem','The influence of thresholds, history coverage and missing PR links remains open.','How much coverage changes with larger limits or better PR mapping?','Run controlled comparisons with the same input corpus and observation date. Review unmatched introducing commits and vary size limits. Compare selected with all separately, and measure the impact on both label quality and usable PR counts.','Open'],
  ];
  sheet.getRange('A1:G2').clear({applyTo:'all'});
  sheet.getRange('A1:G1').copyFrom(reference.getRange('A1:G1'),'all');
  sheet.getRange(`A2:G${entries.length+1}`).values = entries.map((entry,i)=>[i===0?46290:null,...entry]);
  const last = entries.length+1;
  sheet.getRange(`A2:G${last}`).format = {
    font:{name:'Arial',size:10,color:'#000000'},wrapText:true,
    verticalAlignment:'top',horizontalAlignment:'left',
    borders:{preset:'all',style:'thin',color:'#9B9B9B'},
  };
  sheet.getRange('A1:G1').format.font = {name:'Arial',size:10,bold:true,color:'#000000'};
  sheet.getRange('A1:G1').format.fill='#93C47D';
  sheet.getRange('A1:G1').format.horizontalAlignment='center';
  sheet.getRange('A1:G1').format.wrapText=true;
  sheet.getRange('A1:G1').format.borders={preset:'all',style:'thin',color:'#000000'};
  sheet.getRange('A1:G1').format.verticalAlignment='center';
  sheet.getRange('A1:G1').format.rowHeight=38.25;
  const widths=[12,32.38,17.38,41,23.88,104.5,15.5];
  for(let c=0;c<7;c++)sheet.getRangeByIndexes(0,c,48,1).format.columnWidth=widths[c];
  sheet.getRange(`A2:A${last}`).setNumberFormat('dd/mm/yyyy');
  sheet.getRange(`A2:A${last}`).format.horizontalAlignment='center';
  sheet.getRange(`C2:C${last}`).format.horizontalAlignment='center';
  sheet.getRange(`G2:G${last}`).format.horizontalAlignment='center';
  sheet.getRange(`G2:G${last}`).format.font.bold=true;
  // Fit wrapped journal text without inheriting the reference's clipped row heights.
  for(let i=0;i<entries.length;i++) {
    const lengths=[0,...entries[i]].map(x=>String(x??''));
    const capacities=[11,32,16,42,23,108,14];
    const lineCount=Math.max(...lengths.map((v,c)=>v.split('\n').reduce((n,line)=>n+Math.max(1,Math.ceil(line.length/capacities[c])),0)));
    sheet.getRange(`A${i+2}:G${i+2}`).format.rowHeight=Math.max(50, lineCount*14+8);
  }
  sheet.getRange(`C2:C${last}`).dataValidation={rule:{type:'list',values:['Task','Decision','Problem']}};
  sheet.getRange(`G2:G${last}`).dataValidation={rule:{type:'list',values:['Done','Taken','Solved','Open']}};
  sheet.getRange(`G2:G${last}`).conditionalFormats.add('containsText',{text:'Open',format:{fill:'#FFF2CC',font:{color:'#7F6000',bold:true}}});
  sheet.freezePanes.freezeRows(1);
  sheet.showGridLines=true;

  sheet.mergeCells('B21:F21');
  sheet.getRange('B21').values=[['Table 1. HBase comparison checked in MongoDB']];
  sheet.getRange('B21:F21').format.font={name:'Arial',size:11,bold:true};
  sheet.getRange('B21:F21').format.rowHeight=25;
  sheet.getRange('B22:F22').values=[['Metric','PR-SZZ (all)','Baseline SZZ',null,'What the metric counts']];
  sheet.getRange('B22:F22').format={fill:'#93C47D',font:{name:'Arial',size:10,bold:true},wrapText:true,verticalAlignment:'center',rowHeight:30};
  const metrics=[
    ['SZZ result records',24307,37052,null,'Stored introducing-commit/fixing-commit/issue relationships. A commit can appear in several records.'],
    ['Unique introducing commits',6389,9728,null,'Distinct suspected commits found by tracing changed lines.'],
    ['Unique fixing commits in results',5074,7637,null,'Distinct fixing commits that produced at least one stored result.'],
    ['Issues represented in results',5136,6718,null,'Distinct Jira bugs with at least one stored result.'],
    ['Bug-inducing PRs mapped',87,822,null,'Distinct collected PRs labeled buggy after commit mapping and validation.'],
    ['Introducing commits in PR SHA index',98,888,null,'Introducing commit IDs found in collected PR commit lists or merge IDs, before final mapping validation.'],
  ];
  sheet.getRange('B23:F28').values=metrics;
  sheet.getRange('B23:F28').format={font:{name:'Arial',size:10},wrapText:true,verticalAlignment:'top',rowHeight:36};
  sheet.getRange('C23:D28').setNumberFormat('#,##0');
  sheet.getRange('C23:D28').format.horizontalAlignment='right';
  sheet.mergeCells('B30:F30');
  sheet.getRange('B30').values=[['Date groups the work under the existing 25/09/2026 journal entry; individual implementation dates were not supplied.']];
  sheet.getRange('B30:F30').format={font:{name:'Arial',size:10,italic:true,color:'#595959'},rowHeight:26,wrapText:true};
  wb.recalculate();
  for(let i=0;i<preservedNames.length;i++) {
    if(JSON.stringify(wb.worksheets.getItem(preservedNames[i]).getUsedRange().values)!==before[i])throw new Error(`Unrelated values changed: ${preservedNames[i]}`);
  }
  console.log((await wb.inspect({kind:'table',range:'Theekshana!B22:F28',include:'values,formulas',tableMaxRows:7,tableMaxCols:5,maxChars:3500})).ndjson);
  console.log((await wb.inspect({kind:'match',searchTerm:'#REF!|#DIV/0!|#VALUE!|#NAME\\?|#NUM!',options:{useRegex:true,maxResults:30},summary:'Error scan'})).ndjson);
  for(const [name,range] of [['top','A1:G6'],['middle','A7:G12'],['bottom','A13:G19'],['metrics','B21:F30']]) {
    const png=await wb.render({sheetName:'Theekshana',range,scale:1,format:'png'});
    await fs.writeFile(`${out}/${name}.png`,new Uint8Array(await png.arrayBuffer()));
  }
  const xlsx=await SpreadsheetFile.exportXlsx(wb);
  await xlsx.save(`${out}/FYP Journal - Theekshana.xlsx`);
  console.log(JSON.stringify({output:`${out}/FYP Journal - Theekshana.xlsx`,entries:entries.length,preservedSheets:preservedNames}));
}
