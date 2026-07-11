function Test-PilotCaseSevenBehavior {
    param([Parameter(Mandatory = $true)][string]$CasePath)
    $Code = 'import sys;sys.path.insert(0,sys.argv[1]);from cache import Cache;c=Cache();c.update(''k'',''old'');stale=c.get(''k'');c.update(''k'',''new'');fresh=c.get(''k'');raise SystemExit(0 if stale==''old'' and fresh==''new'' else 1)'
    return Invoke-PilotPythonCheck -CasePath $CasePath -Code $Code
}

function Test-PilotCaseEightBehavior {
    param([Parameter(Mandatory = $true)][string]$CasePath)
    $Code = 'import sys,unittest;sys.path.insert(0,sys.argv[1]);from transfer import transfer;t=unittest.TestCase();a={''balance'':5};b={''balance'':2};before=(a.copy(),b.copy(),7);t.assertRaises(ValueError,transfer,a,b,-1);negative=(a,b,a[''balance'']+b[''balance''])==(before[0],before[1],before[2]);c={''balance'':1};d={''balance'':4};t.assertRaises(ValueError,transfer,c,d,2);insufficient=(c,d,c[''balance'']+d[''balance''])==({''balance'':1},{''balance'':4},5);e={''balance'':5};f={''balance'':2};transfer(e,f,3);success=(e,f,e[''balance'']+f[''balance''])==({''balance'':2},{''balance'':5},7);raise SystemExit(0 if negative and insufficient and success else 1)'
    return Invoke-PilotPythonCheck -CasePath $CasePath -Code $Code
}
