; CMOS Studio r5: read-only schematic snapshot, no db/sch mutators.
; OA/SKILL execution is NOT_RUN in cloud. Use only on a saved, closed source.
; Output is a restricted literal record stream, NOT executable SKILL.

procedure(cmosLabROScalar(v)
  cond(
    ((null(v)) list("nil" nil))
    ((v==t) list("true" t))
    ((stringp(v)) list("string" v))
    ((fixp(v)) list("integer" sprintf(nil "%d" v)))
    ((floatp(v)) list("float" sprintf(nil "%.17g" v)))
    (t list("unsupported" sprintf(nil "%L" type(v))))
  )
)

procedure(cmosLabROType(v)
  if(stringp(v) v sprintf(nil "%L" v))
)

procedure(cmosLabROPoint(p dbu)
  let((x y ix iy)
    x=xCoord(p)*dbu
    y=yCoord(p)*dbu
    ix=round(x)
    iy=round(y)
    unless(abs(x-ix)<0.00001 && abs(y-iy)<0.00001
      error("Non-grid coordinate in source capture\n")
    )
    list(ix iy)
  )
)

procedure(cmosLabROBox(b dbu)
  if(b then
    list(cmosLabROPoint(car(b) dbu) cmosLabROPoint(cadr(b) dbu))
  else nil)
)

procedure(cmosLabROProperties(props)
  foreach(mapcar p props
    list(p~>name cmosLabROType(p~>valueType) cmosLabROScalar(p~>value))
  )
)

procedure(cmosLabROCDF(inst)
  let((attempt data)
    attempt=errset(cdfGetInstCDF(inst) nil)
    unless(attempt error("CDF retrieval failed; no completed capture\n"))
    data=car(attempt)
    if(data then
      list("present"
        foreach(mapcar p data~>parameters
          list(p~>name cmosLabROType(p~>paramType)
            cmosLabROScalar(p~>value) cmosLabROScalar(p~>defValue))
        )
      )
    else list("absent" nil))
  )
)

; Capture *all* pin figures, not just the first. For master pins retain
; both master-space and Cadence-transformed containing-cell bbox.
procedure(cmosLabROPinBoxes(term masterDbu sourceDbu tr)
  let((boxes b)
    boxes=nil
    foreach(pin term~>pins
      foreach(fig pin~>figs
        b=fig~>bBox
        boxes=cons(list(fig~>objType
          cmosLabROBox(b masterDbu)
          if(tr then cmosLabROBox(dbTransformBBox(b tr) sourceDbu) else nil))
          boxes)
      )
    )
    reverse(boxes)
  )
)

procedure(cmosLabRONetName(net)
  if(net net~>name nil)
)

procedure(cmosLabROInstance(inst sourceDbu)
  let((m md tr pinTerm pinNet terms conns params cdf)
    m=inst~>master
    unless(m error("Missing instance master\n"))
    md=m~>DBUPerUU
    unless(md>0 && md==round(md) error("Invalid master DBU scale\n"))
    tr=inst~>transform
    ; schematic pins are themselves OA instances. Record them explicitly,
    ; do not classify them as transistors/circuit devices.
    pinTerm=nil
    pinNet=nil
    when(inst~>pin
      pinTerm=inst~>pin~>term~>name
      pinNet=cmosLabRONetName(inst~>pin~>term~>net)
    )
    terms=foreach(mapcar tm m~>terminals
      list(tm~>name tm~>direction
        cmosLabROPinBoxes(tm md sourceDbu tr) dbGetTermNetExpr(tm)
        cmosLabROProperties(tm~>prop))
    )
    conns=foreach(mapcar it inst~>instTerms
      list(it~>name it~>term~>name cmosLabRONetName(it~>net))
    )
    params=cmosLabROProperties(inst~>prop)
    cdf=cmosLabROCDF(inst)
    list("INSTANCE" inst~>name inst~>purpose
      list(m~>libName m~>cellName m~>viewName m~>cellViewType)
      m~>userUnits round(md)
      cmosLabROBox(m~>bBox md)
      cmosLabROPoint(car(tr) sourceDbu) cadr(tr)
      cmosLabROScalar(caddr(tr))
      cmosLabROBox(inst~>bBox sourceDbu)
      pinTerm pinNet terms conns params cdf
      cmosLabROProperties(m~>parameters) dbGetNameNumBit(inst~>name)
    )
  )
)

procedure(cmosLabROCapture(lib cell view outputPath)
  let((cv port dbu counts counter result)
    unless(view=="schematic" error("Only explicit schematic view supported\n"))
    ; User supplies a new path in a fresh private directory. No overwrite.
    when(isFileName(outputPath) || isDir(outputPath)
      error("Capture output already exists\n")
    )
    cv=dbOpenCellViewByType(lib cell view "schematic" "r")
    unless(cv error("Cannot open original schematic read-only\n"))
    unwindProtect(
      progn(
        ; An OA view already open for editing can return the same object.
        ; Abort rather than read an unsaved or write-mode cell.
        unless(cv~>mode=="r" && !cv~>modifiedButNotSaved
          error("Source is not a saved read-only cellview; close editor first\n")
        )
        unless(cv~>libName==lib && cv~>cellName==cell && cv~>viewName==view
          error("Opened source identity does not match request\n")
        )
        dbu=cv~>DBUPerUU
        unless(dbu>0 && dbu==round(dbu) error("Invalid source DBU scale\n"))
        when(cv~>mosaics error("Mosaic instances not supported by scalar capture\n"))
        counter=cv~>modifiedCounter
        counts=list(length(cv~>instances) length(cv~>terminals) length(cv~>nets))
        port=outfile(outputPath "w")
        unless(port error("Cannot create capture report\n"))
        unwindProtect(
          progn(
            fprintf(port "%L\n" list("CMOS_OA_CAPTURE" 1
              cv~>libName cv~>cellName cv~>viewName cv~>cellViewType
              cv~>mode cv~>modifiedButNotSaved cv~>userUnits round(dbu)
              counts cmosLabROProperties(cv~>prop)))
            foreach(net cv~>nets
              fprintf(port "%L\n" list("NET" net~>name net~>sigType net~>numBits
                cmosLabROProperties(net~>prop)))
            )
            foreach(tm cv~>terminals
              fprintf(port "%L\n" list("PORT" tm~>name tm~>direction
                cmosLabRONetName(tm~>net) cmosLabROPinBoxes(tm dbu dbu nil) dbGetTermNetExpr(tm)
                cmosLabROProperties(tm~>prop)))
            )
            foreach(inst cv~>instances
              fprintf(port "%L\n" cmosLabROInstance(inst dbu))
            )
            unless(cv~>mode=="r" && !cv~>modifiedButNotSaved && cv~>modifiedCounter==counter
              error("Source changed during capture; incomplete report\n")
            )
            fprintf(port "%L\n" list("END" counts))
            result=t
          )
          close(port)
        )
      )
      dbClose(cv)
    )
    result
  )
)
